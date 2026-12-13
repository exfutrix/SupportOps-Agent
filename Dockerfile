FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY pyproject.toml README.md AGENTS.md ./
COPY src ./src

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

# Containers must listen on all interfaces; override via APP_HOST if needed.
ENV APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    DEMO_UI_AUTO_AUTH=false

EXPOSE 8000

CMD ["python", "-m", "supportops"]
