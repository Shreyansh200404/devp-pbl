FROM docker:29-cli AS builder

# Alpine package versions follow the Docker CLI base image's repository state.
# hadolint ignore=DL3018
RUN apk add --no-cache python3 py3-pip py3-virtualenv
WORKDIR /build
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY ops/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM docker/compose-bin:v5.8.1 AS compose-plugin

FROM docker:29-cli AS runtime
# Alpine package versions follow the Docker CLI base image's repository state.
# hadolint ignore=DL3018
RUN apk add --no-cache python3 \
    && apk upgrade --no-cache \
    && rm -f /usr/local/libexec/docker/cli-plugins/docker-compose
COPY --from=compose-plugin /docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=builder /opt/venv /opt/venv
COPY ops/app.py .
EXPOSE 8081
CMD ["python", "app.py"]
