FROM docker:27-cli AS builder

RUN apk add --no-cache python3 py3-pip py3-virtualenv
WORKDIR /build
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY ops/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

FROM docker:27-cli AS runtime
RUN apk add --no-cache python3
WORKDIR /app
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=builder /opt/venv /opt/venv
COPY ops/app.py .
EXPOSE 8081
CMD ["python", "app.py"]
