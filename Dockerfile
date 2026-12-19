FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY pyproject.toml requirements.txt README.md ./
COPY src ./src
COPY web ./web

RUN pip install --upgrade pip \
    && pip install -r requirements.txt \
    && pip install --no-deps . \
    && mkdir -p /app/data

EXPOSE 8000

CMD ["octopus-analysis", "serve", "--host", "0.0.0.0", "--port", "8000", "--no-browser"]
