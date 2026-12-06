import json
import os
import time
import uuid
from decimal import Decimal, InvalidOperation

import jwt
import mysql.connector
import pika
import redis
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

if __package__:
    from ..observability import instrument_flask
else:
    from observability import instrument_flask

app = Flask(__name__)
instrument_flask(app, "products")
SECRET = os.getenv("JWT_SECRET", "local-demo-secret-change-me")
cache = redis.Redis(host=os.getenv("REDIS_HOST", "redis"), decode_responses=True)


def db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "mysql"),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", "rootpass"),
        database="products_db",
    )


def claims():
    try:
        return jwt.decode(
            request.headers["Authorization"].split()[1],
            SECRET,
            algorithms=["HS256"],
        )
    except Exception:
        return None


@app.errorhandler(HTTPException)
def handle_http_error(error):
    return jsonify(error=error.description), error.code or 500


@app.errorhandler(mysql.connector.Error)
def handle_database_error(error):
    app.logger.exception("Products database request failed")
    return jsonify(error="Database unavailable"), 503


@app.errorhandler(redis.RedisError)
def handle_cache_error(error):
    app.logger.exception("Products cache request failed")
    return jsonify(error="Product cache unavailable"), 503


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    app.logger.exception("Unhandled Products API error")
    return jsonify(error="Internal server error"), 500


def initialize_database():
    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS products(
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    name VARCHAR(150),
                    description TEXT,
                    price DECIMAL(10,2),
                    stock INT DEFAULT 0,
                    category VARCHAR(100) NOT NULL DEFAULT 'General',
                    status VARCHAR(20) NOT NULL DEFAULT 'active'
                )"""
            )
            cursor.execute("SHOW COLUMNS FROM products")
            columns = {row[0] for row in cursor.fetchall()}
            if "category" not in columns:
                cursor.execute(
                    "ALTER TABLE products ADD COLUMN category VARCHAR(100) NOT NULL DEFAULT 'General'"
                )
            if "status" not in columns:
                cursor.execute(
                    "ALTER TABLE products ADD COLUMN status VARCHAR(20) NOT NULL DEFAULT 'active'"
                )
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS inventory_adjustments(
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    reference VARCHAR(128) NOT NULL UNIQUE,
                    product_id INT NOT NULL,
                    quantity INT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX inventory_adjustments_product_id (product_id)
                )"""
            )
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS wishlist_items(
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    user_id VARCHAR(40) NOT NULL,
                    product_id INT NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE KEY wishlist_user_product (user_id, product_id),
                    INDEX wishlist_user_created (user_id, created_at)
                )"""
            )
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()


def validated_product(data):
    if not isinstance(data, dict):
        raise ValueError("A JSON object is required")
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 150:
        raise ValueError("Product name is required and must be 150 characters or less")
    try:
        raw_price = data["price"]
        raw_stock = data.get("stock", 0)
        if isinstance(raw_price, bool) or isinstance(raw_stock, bool):
            raise ValueError
        price = Decimal(str(raw_price))
        if isinstance(raw_stock, float) and not raw_stock.is_integer():
            raise ValueError
        stock = int(raw_stock)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise ValueError("Valid price and stock required") from None
    if not price.is_finite() or price < 0 or stock < 0:
        raise ValueError("Price and stock must be non-negative values")
    if price.as_tuple().exponent < -2 or price > Decimal("99999999.99"):
        raise ValueError("Price must have at most two decimal places and fit the catalog")
    description = data.get("description", "")
    if not isinstance(description, str) or len(description) > 5000:
        raise ValueError("Product description must be text no longer than 5,000 characters")
    category = data.get("category", "General")
    if not isinstance(category, str) or not category.strip() or len(category.strip()) > 100:
        raise ValueError("Product category is required and must be 100 characters or less")
    status = data.get("status", "active")
    if not isinstance(status, str) or status not in {"active", "inactive"}:
        raise ValueError("Product status must be active or inactive")
    return name.strip(), description, price, stock, category.strip(), status


def internal_orders_service():
    user = claims()
    return user if user and user.get("sub") == "orders-service" and user.get("role") == "service" else None


def publish_event(payload):
    payload.setdefault("event_id", str(uuid.uuid4()))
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


def publish_inventory_event(product_id, quantity, stock, reference):
    try:
        publish_event(
            {
                "event": "INVENTORY_UPDATED",
                "product_id": product_id,
                "quantity_delta": quantity,
                "stock": stock,
                "reference": reference,
            }
        )
    except (pika.exceptions.AMQPError, OSError):
        app.logger.exception("Could not publish inventory update event")


@app.get("/health")
def health():
    try:
        connection = db()
        connection.close()
        cache.ping()
    except mysql.connector.Error:
        app.logger.exception("Products database health check failed")
        return jsonify(
            service="products", status="unavailable", error="Database unavailable"
        ), 503
    except redis.RedisError:
        app.logger.exception("Products cache health check failed")
        return jsonify(
            service="products", status="unavailable", error="Product cache unavailable"
        ), 503
    return jsonify(service="products", status="ok")


@app.get("/")
def listing():
    user = claims() if request.headers.get("Authorization") else None
    try:
        cached = None if user and user.get("role") == "admin" else cache.get("products")
    except redis.RedisError:
        app.logger.exception("Product cache read failed; using MySQL")
        cached = None
    if cached:
        try:
            return jsonify(json.loads(cached)), 200, {"X-Cache": "HIT"}
        except json.JSONDecodeError:
            app.logger.warning("Discarding invalid cached products JSON")
            try:
                cache.delete("products")
            except redis.RedisError:
                app.logger.exception("Could not remove invalid product cache entry")

    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            if user and user.get("role") == "admin":
                cursor.execute("SELECT * FROM products ORDER BY id DESC")
            else:
                cursor.execute(
                    "SELECT * FROM products WHERE status='active' ORDER BY id DESC"
                )
            products = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()

    if not user or user.get("role") != "admin":
        try:
            cache.setex("products", 30, json.dumps(products, default=str))
        except redis.RedisError:
            app.logger.exception("Product cache write failed; returning MySQL results")
    return jsonify(products), 200, {"X-Cache": "MISS"}


@app.get("/wishlist")
def wishlist():
    user = claims()
    if not user or not user.get("sub") or user.get("role") not in {"customer", "admin"}:
        return jsonify(error="JWT required"), 401

    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                """SELECT p.*, w.created_at AS saved_at
                   FROM wishlist_items AS w
                   JOIN products AS p ON p.id=w.product_id
                   WHERE w.user_id=%s AND p.status='active'
                   ORDER BY w.created_at DESC, w.id DESC""",
                (str(user["sub"]),),
            )
            products = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()
    return jsonify(products)


@app.post("/wishlist")
def add_to_wishlist():
    user = claims()
    if not user or not user.get("sub") or user.get("role") not in {"customer", "admin"}:
        return jsonify(error="JWT required"), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    product_id = data.get("product_id")
    if isinstance(product_id, bool):
        return jsonify(error="A valid product_id is required"), 400
    if isinstance(product_id, float) and not product_id.is_integer():
        return jsonify(error="A valid product_id is required"), 400
    try:
        product_id = int(product_id)
    except (TypeError, ValueError):
        return jsonify(error="A valid product_id is required"), 400
    if product_id < 1:
        return jsonify(error="A valid product_id is required"), 400

    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT id FROM products WHERE id=%s AND status='active'",
                (product_id,),
            )
            if not cursor.fetchone():
                return jsonify(error="Product not found"), 404
            cursor.execute(
                """INSERT IGNORE INTO wishlist_items(user_id, product_id)
                   VALUES(%s, %s)""",
                (str(user["sub"]), product_id),
            )
            saved = cursor.rowcount == 1
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()

    return jsonify(product_id=product_id, saved=True), 201 if saved else 200


@app.delete("/wishlist/<int:product_id>")
def remove_from_wishlist(product_id):
    user = claims()
    if not user or not user.get("sub") or user.get("role") not in {"customer", "admin"}:
        return jsonify(error="JWT required"), 401

    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "DELETE FROM wishlist_items WHERE user_id=%s AND product_id=%s",
                (str(user["sub"]), product_id),
            )
            if cursor.rowcount == 0:
                return jsonify(error="Wishlist item not found"), 404
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()
    return jsonify(product_id=product_id, removed=True)


@app.post("/")
def add():
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401
    if user.get("role") != "admin":
        return jsonify(error="Admin role required"), 403

    try:
        name, description, price, stock, category, status = validated_product(
            request.get_json()
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400

    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                """INSERT INTO products(name,description,price,stock,category,status)
                   VALUES(%s,%s,%s,%s,%s,%s)""",
                (name, description, price, stock, category, status),
            )
            connection.commit()
            product_id = cursor.lastrowid
        finally:
            cursor.close()
    finally:
        connection.close()

    try:
        cache.delete("products")
    except redis.RedisError:
        app.logger.exception("Product cache invalidation failed after product insert")
    return jsonify(id=product_id), 201


@app.put("/<int:product_id>")
def update(product_id):
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401
    if user.get("role") != "admin":
        return jsonify(error="Admin role required"), 403

    try:
        name, description, price, stock, category, status = validated_product(
            request.get_json()
        )
    except ValueError as error:
        return jsonify(error=str(error)), 400

    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                """UPDATE products
                   SET name=%s, description=%s, price=%s, stock=%s,
                       category=%s, status=%s
                   WHERE id=%s""",
                (name, description, price, stock, category, status, product_id),
            )
            if cursor.rowcount == 0:
                cursor.execute("SELECT id FROM products WHERE id=%s", (product_id,))
                if not cursor.fetchone():
                    return jsonify(error="Product not found"), 404
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()

    try:
        cache.delete("products")
    except redis.RedisError:
        app.logger.exception("Product cache invalidation failed after product update")
    try:
        publish_event({"event": "PRODUCT_UPDATED", "product_id": product_id})
    except (pika.exceptions.AMQPError, OSError):
        app.logger.exception("Could not publish product update event")
    return jsonify(id=product_id, message="Product updated")


@app.delete("/<int:product_id>")
def delete(product_id):
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401
    if user.get("role") != "admin":
        return jsonify(error="Admin role required"), 403

    connection = db()
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "UPDATE products SET status='inactive' WHERE id=%s AND status!='inactive'",
                (product_id,),
            )
            if cursor.rowcount == 0:
                cursor.execute("SELECT id FROM products WHERE id=%s", (product_id,))
                if not cursor.fetchone():
                    return jsonify(error="Product not found"), 404
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()

    try:
        cache.delete("products")
    except redis.RedisError:
        app.logger.exception("Product cache invalidation failed after product deletion")
    return jsonify(id=product_id, message="Product archived")


@app.post("/internal/inventory/adjust")
def adjust_inventory():
    if not internal_orders_service():
        return jsonify(error="Orders service authorization required"), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    reference = data.get("reference")
    product_id = data.get("product_id")
    quantity = data.get("quantity")
    if not isinstance(reference, str) or not reference.strip() or len(reference) > 128:
        return jsonify(error="A valid inventory reference is required"), 400
    try:
        if isinstance(product_id, bool) or isinstance(quantity, bool):
            raise ValueError
        product_id = int(product_id)
        if isinstance(quantity, float) and not quantity.is_integer():
            raise ValueError
        quantity = int(quantity)
    except (TypeError, ValueError):
        return jsonify(error="Valid product_id and quantity are required"), 400
    if product_id < 1 or quantity == 0:
        return jsonify(error="Product ID must be positive and quantity cannot be zero"), 400

    connection = db()
    try:
        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                "SELECT stock, status FROM products WHERE id=%s FOR UPDATE",
                (product_id,),
            )
            product = cursor.fetchone()
            if not product:
                connection.rollback()
                return jsonify(error="Product not found"), 404
            cursor.execute(
                "SELECT product_id, quantity FROM inventory_adjustments WHERE reference=%s FOR UPDATE",
                (reference,),
            )
            previous = cursor.fetchone()
            if previous:
                if int(previous["product_id"]) != product_id or int(previous["quantity"]) != quantity:
                    connection.rollback()
                    return jsonify(error="Inventory reference was already used differently"), 409
                connection.commit()
                try:
                    cache.delete("products")
                except redis.RedisError:
                    app.logger.exception(
                        "Product cache invalidation failed after inventory retry"
                    )
                return jsonify(
                    product_id=product_id,
                    stock=int(product["stock"]),
                    applied=False,
                )

            if quantity < 0 and product["status"] != "active":
                connection.rollback()
                return jsonify(error="Inactive products cannot be reserved"), 409
            updated_stock = int(product["stock"]) + quantity
            if updated_stock < 0:
                connection.rollback()
                return jsonify(error="Insufficient stock"), 409
            cursor.execute(
                "UPDATE products SET stock=%s WHERE id=%s",
                (updated_stock, product_id),
            )
            cursor.execute(
                """INSERT INTO inventory_adjustments(reference,product_id,quantity)
                   VALUES(%s,%s,%s)""",
                (reference, product_id, quantity),
            )
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()

    try:
        cache.delete("products")
    except redis.RedisError:
        app.logger.exception("Product cache invalidation failed after inventory adjustment")
    publish_inventory_event(product_id, quantity, updated_stock, reference)
    return jsonify(product_id=product_id, stock=updated_stock, applied=True)


if __name__ == "__main__":
    initialized = False
    for _ in range(30):
        try:
            initialize_database()
            initialized = True
            break
        except mysql.connector.Error:
            app.logger.exception("Products database initialization failed")
            time.sleep(2)
    if not initialized:
        app.logger.error("Products started without a database connection")
    app.run(host="0.0.0.0", port=5002)
