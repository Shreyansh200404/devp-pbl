import hashlib
import json
import os
import sqlite3
import threading
import time

import pika
from flask import Flask, jsonify

if __package__:
    from ..observability import instrument_flask
else:
    from observability import instrument_flask

health_app = Flask(__name__)
instrument_flask(health_app, "notifications")
broker_connected = threading.Event()
EVENT_DATABASE = os.getenv("NOTIFICATIONS_DATABASE", "/data/processed-events.sqlite3")


def initialize_event_database():
    directory = os.path.dirname(EVENT_DATABASE)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with sqlite3.connect(EVENT_DATABASE) as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS processed_events(
                event_id TEXT PRIMARY KEY,
                processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )"""
        )


def claim_event(event_id):
    with sqlite3.connect(EVENT_DATABASE, timeout=5) as connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO processed_events(event_id) VALUES(?)",
            (event_id,),
        )
        return cursor.rowcount == 1


@health_app.get("/health")
def health():
    status = "ok" if broker_connected.is_set() else "waiting_for_broker"
    return jsonify(service="notifications", status=status), 200 if broker_connected.is_set() else 503


def handle_order_event(channel, method, properties, body):
    try:
        event = json.loads(body)
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        health_app.logger.error("Discarding invalid order event: %s", error)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        return
    if not isinstance(event, dict):
        health_app.logger.error("Discarding order event with an invalid payload")
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        return
    event_type = event.get("event")
    if event_type not in {
        "USER_REGISTERED",
        "ORDER_CREATED",
        "ORDER_PROCESSING",
        "ORDER_SHIPPED",
        "ORDER_DELIVERED",
        "ORDER_CANCELLED",
        "INVENTORY_UPDATED",
        "PRODUCT_UPDATED",
        "PAYMENT_SUCCESS",
        "PAYMENT_FAILED",
    }:
        health_app.logger.error("Discarding unsupported event type: %s", event_type)
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        return
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        event_id = hashlib.sha256(body).hexdigest()
    try:
        first_delivery = claim_event(event_id)
    except sqlite3.Error:
        health_app.logger.exception("Could not record event delivery")
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
        return
    if not first_delivery:
        channel.basic_ack(delivery_tag=method.delivery_tag)
        return
    print(
        "NOTIFICATION:",
        event_type,
        "event",
        event_id,
        "order",
        event.get("order_ref", "n/a"),
        "user",
        event.get("user_id", event.get("email", "n/a")),
        flush=True,
    )
    channel.basic_ack(delivery_tag=method.delivery_tag)


def run_worker():
    initialize_event_database()
    threading.Thread(
        target=lambda: health_app.run(
            host="0.0.0.0", port=5005, use_reloader=False, threaded=True
        ),
        daemon=True,
    ).start()
    while True:
        connection = None
        try:
            connection = pika.BlockingConnection(
                pika.URLParameters(
                    os.getenv(
                        "RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/%2F"
                    )
                )
            )
            channel = connection.channel()
            channel.queue_declare(queue="order_events", durable=True)
            channel.queue_declare(
                queue="order_events_dead_letter",
                durable=True,
            )
            channel.queue_declare(
                queue="order_events_v2",
                durable=True,
                arguments={
                    "x-dead-letter-exchange": "",
                    "x-dead-letter-routing-key": "order_events_dead_letter",
                },
            )
            channel.basic_qos(prefetch_count=1)
            channel.basic_consume(queue="order_events", on_message_callback=handle_order_event)
            channel.basic_consume(queue="order_events_v2", on_message_callback=handle_order_event)
            broker_connected.set()
            print("Notification worker listening", flush=True)
            channel.start_consuming()
            broker_connected.clear()
        except (pika.exceptions.AMQPError, OSError) as error:
            broker_connected.clear()
            health_app.logger.error("Waiting for RabbitMQ: %s", error)
            if connection and connection.is_open:
                connection.close()
            time.sleep(5)


if __name__ == "__main__":
    run_worker()
