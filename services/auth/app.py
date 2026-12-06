import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import mysql.connector
import pika
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

if __package__:
    from ..observability import instrument_flask
else:
    from observability import instrument_flask

app = Flask(__name__)
instrument_flask(app, "auth")
SECRET = os.getenv("JWT_SECRET", "local-demo-secret-change-me")


def db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "mysql"),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", "rootpass"),
        database="auth_db",
    )


@app.errorhandler(HTTPException)
def handle_http_error(error):
    return jsonify(error=error.description), error.code or 500


@app.errorhandler(mysql.connector.Error)
def handle_database_error(error):
    app.logger.exception("Auth database request failed")
    return jsonify(error="Database unavailable"), 503


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    app.logger.exception("Unhandled Auth API error")
    return jsonify(error="Internal server error"), 500


def claims():
    try:
        return jwt.decode(
            request.headers["Authorization"].split()[1],
            SECRET,
            algorithms=["HS256"],
        )
    except Exception:
        return None


def is_admin():
    user = claims()
    return user if user and user.get("role") == "admin" else None


def publish_event(payload):
    connection = pika.BlockingConnection(
        pika.URLParameters(
            os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F")
        )
    )
    try:
        channel = connection.channel()
        channel.queue_declare(queue="order_events_dead_letter", durable=True)
        channel.queue_declare(
            queue="order_events_v2",
            durable=True,
            arguments={
                "x-dead-letter-exchange": "",
                "x-dead-letter-routing-key": "order_events_dead_letter",
            },
        )
        channel.basic_publish(
            exchange="",
            routing_key="order_events_v2",
            body=json.dumps(payload),
            properties=pika.BasicProperties(delivery_mode=2),
        )
    finally:
        connection.close()


def init():
    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS users(
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    email VARCHAR(190) UNIQUE,
                    password_hash VARCHAR(255),
                    role VARCHAR(20) DEFAULT 'customer',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            cursor.execute("SHOW COLUMNS FROM users")
            columns = {row[0] for row in cursor.fetchall()}
            if "created_at" not in columns:
                cursor.execute(
                    "ALTER TABLE users ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
                )
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()


@app.get("/health")
def health():
    try:
        connection = db()
        connection.close()
    except mysql.connector.Error:
        app.logger.exception("Auth database health check failed")
        return jsonify(
            service="auth", status="unavailable", error="Database unavailable"
        ), 503
    return jsonify(service="auth", status="ok")


@app.get("/users")
def list_users():
    if not is_admin():
        return jsonify(error="Admin role required"), 403
    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                "SELECT id, email, role, created_at FROM users ORDER BY id DESC"
            )
            users = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()
    return jsonify(users)


@app.patch("/users/<int:user_id>/role")
def update_user_role(user_id):
    actor = is_admin()
    if not actor:
        return jsonify(error="Admin role required"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or data.get("role") not in {"admin", "customer"}:
        return jsonify(error="Role must be admin or customer"), 400

    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT id, role FROM users WHERE id=%s", (user_id,))
            target = cursor.fetchone()
            if not target:
                return jsonify(error="User not found"), 404
            if (
                str(actor.get("sub")) == str(user_id)
                and target["role"] == "admin"
                and data["role"] != "admin"
            ):
                cursor.execute("SELECT COUNT(*) AS count FROM users WHERE role='admin'")
                if cursor.fetchone()["count"] <= 1:
                    return jsonify(error="The last administrator cannot be demoted"), 409
            cursor.execute("UPDATE users SET role=%s WHERE id=%s", (data["role"], user_id))
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()
    return jsonify(id=user_id, role=data["role"])


@app.post("/register")
def register():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400

    email = data.get("email")
    password = data.get("password")
    email = email.lower().strip() if isinstance(email, str) else ""
    if not email or not isinstance(password, str) or len(password) < 8:
        return jsonify(error="Email and password (minimum 8 characters) required"), 400

    connection = None
    cursor = None
    try:
        connection = db()
        cursor = connection.cursor()
        cursor.execute(
            "INSERT INTO users(email,password_hash) VALUES(%s,%s)",
            (email, generate_password_hash(password)),
        )
        user_id = cursor.lastrowid
        connection.commit()
    except mysql.connector.IntegrityError:
        return jsonify(error="Email already registered"), 409
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()
    try:
        publish_event(
            {
                "event": "USER_REGISTERED",
                "event_id": str(uuid.uuid4()),
                "user_id": str(user_id),
            }
        )
    except (pika.exceptions.AMQPError, OSError):
        app.logger.exception("Could not publish user registration event")
    return jsonify(message="Registered", email=email), 201


@app.post("/login")
def login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400

    email = data.get("email")
    email = email.lower().strip() if isinstance(email, str) else ""
    password = data.get("password")
    password = password if isinstance(password, str) else ""
    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT * FROM users WHERE email=%s", (email,))
            user = cursor.fetchone()
        finally:
            cursor.close()
    finally:
        connection.close()

    if not user or not check_password_hash(user["password_hash"], password):
        return jsonify(error="Invalid credentials"), 401
    token = jwt.encode(
        {
            "sub": str(user["id"]),
            "email": user["email"],
            "role": user["role"],
            "exp": datetime.now(timezone.utc) + timedelta(hours=4),
        },
        SECRET,
        algorithm="HS256",
    )
    return jsonify(
        access_token=token,
        user={"email": user["email"], "role": user["role"]},
    )


if __name__ == "__main__":
    initialized = False
    for _ in range(30):
        try:
            init()
            initialized = True
            break
        except mysql.connector.Error:
            app.logger.exception("Auth database initialization failed")
            time.sleep(2)
    if not initialized:
        app.logger.error("Auth started without a database connection")
    app.run(host="0.0.0.0", port=5001)
