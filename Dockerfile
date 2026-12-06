FROM python:3.12-slim

WORKDIR /srv

# зависимости отдельным слоем: пока requirements.txt не менялся, слой берётся из кэша
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY db ./db
COPY exchange ./exchange
COPY tests ./tests
COPY scripts ./scripts
COPY pytest.ini setup.cfg ./

ARG VERSION=dev
ARG COMMIT=unknown
LABEL org.opencontainers.image.title="logguard" org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.revision="${COMMIT}"
ENV TZ_NAME=Europe/Kaliningrad PYTHONUNBUFFERED=1 APP_VERSION=${VERSION} APP_COMMIT=${COMMIT}
EXPOSE 8000

# по умолчанию - HTTP API и веб-панель; команды: docker compose run --rm app python -m app.main ...
CMD ["python", "-m", "app.main", "serve", "--port", "8000"]
