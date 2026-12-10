# Build stage: Tailwind CSS
FROM node:20-alpine AS build
WORKDIR /build
COPY package*.json ./
RUN apk add --no-cache git && \
    git config --global url."https://github.com/".insteadOf "ssh://git@github.com/" && \
    npm ci
COPY tailwind.config.js .
COPY static/css/ ./static/css/
COPY templates/ ./templates/
# Copy automation-themes templates into templates/ so:
# 1. Tailwind content scanner can find them (tailwind.config.js)
# 2. Jinja2 FileSystemLoader can resolve {% extends "automation-themes/templates/base.html" %}
# Copy automation-themes templates — skip files that already exist as local overrides
RUN mkdir -p templates/automation-themes/templates && \
    cp -rn node_modules/@steff-sson/automation-themes/templates/* templates/automation-themes/templates/ || true
RUN npx @tailwindcss/cli -i ./static/css/style.css -o ./static/css/output.css --minify

# Runtime stage
FROM python:3.12-slim
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    ffmpeg \
    && pip install --no-cache-dir --upgrade pip \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /build/static/css/output.css ./static/css/output.css
COPY . .
# Copy merged templates from build stage (includes automation-themes)
COPY --from=build /build/templates/ ./templates/
RUN python3 -m venv .venv && .venv/bin/pip install --no-cache-dir --upgrade pip && .venv/bin/pip install --no-cache-dir .
RUN useradd -m -u 1000 appuser && mkdir -p /app/data && chown -R appuser:appuser /app
USER appuser
EXPOSE 8500
CMD [".venv/bin/uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8500"]
