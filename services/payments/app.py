import os
import uuid

import jwt
from flask import Flask, jsonify, request

if __package__:
    from ..observability import instrument_flask
else:
    from observability import instrument_flask

app = Flask(__name__)
instrument_flask(app, "payments")
SECRET = os.getenv("JWT_SECRET", "local-demo-secret-change-me")


def trusted_orders_service():
    try:
        token = request.headers["Authorization"].split()[1]
        user = jwt.decode(token, SECRET, algorithms=["HS256"])
        return user.get("sub") == "orders-service" and user.get("role") == "service"
    except Exception:
        return False


@app.get("/health")
def health():
    return jsonify(service="payments", status="ok")


@app.post("/simulate")
def pay():
    if not trusted_orders_service():
        return jsonify(error="Orders service authorization required"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    order_ref = data.get("order_ref")
    force_failure = data.get("force_failure", False)
    if not isinstance(order_ref, str) or not order_ref.strip():
        return jsonify(error="order_ref required"), 400
    if not isinstance(force_failure, bool):
        return jsonify(error="force_failure must be a boolean"), 400
    return jsonify(
        transaction_id=str(uuid.uuid4()),
        order_ref=order_ref,
        status="FAILED" if force_failure else "SUCCESS",
        note="Simulation only; no real payment processed",
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5004)
