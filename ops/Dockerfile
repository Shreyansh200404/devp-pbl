FROM docker:27-cli

RUN apk add --no-cache python3 py3-pip py3-virtualenv
WORKDIR /app
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY ops/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ops/app.py .
EXPOSE 8081
CMD ["python", "app.py"]
