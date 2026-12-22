# Theme-Templates holen: weitzelnet-ui (Branch dist, v1/templates/*) → theme/weitzelnet/
FROM python:3.14-alpine AS theme
RUN apk add --no-cache make curl
WORKDIR /build
COPY Makefile ./
RUN make theme

# Runtime stage
FROM python:3.14-alpine
RUN apk upgrade --no-cache && apk add --no-cache ffmpeg tzdata \
    && pip install --no-cache-dir --upgrade pip
WORKDIR /app
COPY . .
# Theme-Templates aus dem Theme-Stage (theme/ steht in .dockerignore)
COPY --from=theme /build/theme ./theme
RUN python3 -m venv .venv && .venv/bin/pip install --no-cache-dir --upgrade pip && .venv/bin/pip install --no-cache-dir .
RUN adduser -D -u 1000 appuser && mkdir -p /app/data && chown -R appuser:appuser /app
# Config liegt im Daten-Volume: beschreibbar über die Weboberfläche, bleibt beim Update erhalten
ENV CONFIG_PATH=/app/data/config.env
USER appuser
EXPOSE 8500
CMD [".venv/bin/uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8500"]
