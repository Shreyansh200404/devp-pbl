import time

from flask import Flask, Response, g, request
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

REQUEST_COUNT = Counter(
    "http_requests",
    "Total HTTP requests served by application services",
    ("service", "method", "endpoint", "status"),
)
REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ("service", "method", "endpoint"),
)


def instrument_flask(app: Flask, service: str) -> None:
    @app.before_request
    def start_request_timer():
        g.prometheus_started_at = time.perf_counter()

    @app.after_request
    def record_request(response):
        if request.path != "/metrics":
            endpoint = request.url_rule.rule if request.url_rule else "unmatched"
            labels = {
                "service": service,
                "method": request.method,
                "endpoint": endpoint,
            }
            REQUEST_COUNT.labels(**labels, status=str(response.status_code)).inc()
            REQUEST_DURATION.labels(**labels).observe(
                time.perf_counter() - g.prometheus_started_at
            )
        return response

    @app.get("/metrics", endpoint=f"{service}_prometheus_metrics")
    def prometheus_metrics():
        return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
