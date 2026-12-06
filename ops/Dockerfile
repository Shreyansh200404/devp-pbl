FROM docker:29-cli AS builder

# Alpine package versions follow the Docker CLI base image's repository state.
# hadolint ignore=DL3018
RUN apk add --no-cache python3 py3-pip py3-virtualenv
WORKDIR /build
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY ops/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && pip check \
    && pip uninstall --yes pip

FROM golang:1.26.11-alpine3.23 AS compose-builder
WORKDIR /src
ADD --checksum=sha256:186a0cd4ba95a5a9b98f4768d86d3ea29b9e8d96ec09df0eec50f4bf6be8deaf \
    https://github.com/docker/compose/archive/60046ef6022f64924562cb01806aaee0353ea5a1.tar.gz \
    /tmp/compose.tar.gz
RUN tar -xzf /tmp/compose.tar.gz --strip-components=1 -C /src \
    && go mod edit \
        -require=golang.org/x/net@v0.62.0 \
        -require=golang.org/x/crypto@v0.58.1-0.20261009181718-2f1f834330b2 \
        -require=go.opentelemetry.io/otel@v1.47.0 \
        -require=go.opentelemetry.io/otel/sdk@v1.47.0 \
        -require=go.opentelemetry.io/otel/trace@v1.47.0 \
    && go mod tidy \
    && CGO_ENABLED=0 go build -trimpath -tags=e2e \
        -ldflags="-w -X github.com/docker/compose/v5/internal.Version=v5.8.1" \
        -o /docker-compose ./cmd

FROM docker:29-cli AS runtime
# Alpine package versions follow the Docker CLI base image's repository state.
# hadolint ignore=DL3018
RUN apk add --no-cache python3 \
    && apk upgrade --no-cache \
    && rm -f \
        /usr/local/libexec/docker/cli-plugins/docker-buildx \
        /usr/local/libexec/docker/cli-plugins/docker-compose
COPY --from=compose-builder /docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
RUN addgroup -S -g 10001 ops \
    && adduser -S -D -H -u 10001 -G ops ops \
    && mkdir -p /data \
    && chown ops:ops /data
WORKDIR /app
ENV HOME=/tmp PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=builder /opt/venv /opt/venv
COPY ops/app.py .
EXPOSE 8081
USER 10001:10001
CMD ["python", "app.py"]
