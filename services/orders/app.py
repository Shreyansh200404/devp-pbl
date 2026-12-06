import json
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import jwt
import mysql.connector
import pika
import requests
from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

if __package__:
    from ..observability import instrument_flask
else:
    from observability import instrument_flask

app = Flask(__name__)
instrument_flask(app, "orders")
SECRET = os.getenv("JWT_SECRET", "local-demo-secret-change-me")


def db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "mysql"),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", "rootpass"),
        database="orders_db",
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


def service_token():
    return jwt.encode(
        {
            "sub": "orders-service",
            "role": "service",
            "exp": datetime.now(timezone.utc) + timedelta(minutes=2),
        },
        SECRET,
        algorithm="HS256",
    )


class InventoryServiceError(Exception):
    def __init__(self, message, status_code):
        super().__init__(message)
        self.status_code = status_code


def adjust_inventory(reference, product_id, quantity):
    try:
        response = requests.post(
            "http://products:5002/internal/inventory/adjust",
            json={
                "reference": reference,
                "product_id": product_id,
                "quantity": quantity,
            },
            headers={"Authorization": f"Bearer {service_token()}"},
            timeout=5,
        )
    except requests.RequestException as error:
        raise InventoryServiceError("Product inventory service is unavailable", 503) from error
    try:
        result = response.json()
    except ValueError as error:
        raise InventoryServiceError("Product inventory service returned invalid data", 503) from error
    if not response.ok:
        raise InventoryServiceError(
            result.get("error", "Inventory adjustment was rejected"),
            response.status_code if response.status_code in {404, 409} else 503,
        )
    return result


def restore_reservations(order_ref, order_items):
    for item in order_items:
        try:
            adjust_inventory(
                f"{order_ref}:restore:{item['product_id']}",
                int(item["product_id"]),
                int(item["quantity"]),
            )
        except InventoryServiceError:
            app.logger.exception(
                "Inventory restoration failed for order %s product %s",
                order_ref,
                item.get("product_id"),
            )
            raise


def event(data):
    data.setdefault("event_id", str(uuid.uuid4()))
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
            body=json.dumps(data),
            properties=pika.BasicProperties(delivery_mode=2),
        )
    finally:
        connection.close()


@app.errorhandler(HTTPException)
def handle_http_error(error):
    return jsonify(error=error.description), error.code or 500


@app.errorhandler(mysql.connector.Error)
def handle_database_error(error):
    app.logger.exception("Orders database request failed")
    return jsonify(error="Order service database unavailable"), 503


@app.get("/health")
def health():
    try:
        connection = db()
        connection.close()
    except mysql.connector.Error:
        app.logger.exception("Orders database health check failed")
        return jsonify(
            service="orders", status="unavailable", error="Database unavailable"
        ), 503
    return jsonify(service="orders", status="ok")


def admin_user():
    user = claims()
    return user if user and user.get("role") == "admin" else None


def serialize_order(order):
    if isinstance(order.get("items"), (str, bytes, bytearray)):
        try:
            order["items"] = json.loads(order["items"])
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            order["items"] = []
    return order


@app.get("/")
def listing():
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401

    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            if user.get("role") == "admin":
                cursor.execute("SELECT * FROM orders ORDER BY id DESC")
            else:
                cursor.execute(
                    "SELECT * FROM orders WHERE user_id=%s ORDER BY id DESC",
                    (user["sub"],),
                )
            orders = [serialize_order(order) for order in cursor.fetchall()]
        finally:
            cursor.close()
    finally:
        connection.close()
    return jsonify(orders)


@app.get("/admin/analytics")
def admin_analytics():
    if not admin_user():
        return jsonify(error="Admin role required"), 403
    try:
        low_stock_threshold = int(request.args.get("low_stock_threshold", "5"))
    except ValueError:
        return jsonify(error="low_stock_threshold must be a whole number"), 400
    if not 0 <= low_stock_threshold <= 10000:
        return jsonify(error="low_stock_threshold must be from 0 to 10,000"), 400
    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute(
                """SELECT
                       COUNT(*) AS total_orders,
                       SUM(status='PENDING') AS pending_orders,
                       SUM(status='PROCESSING') AS processing_orders,
                       SUM(status='SHIPPED') AS shipped_orders,
                       SUM(status='DELIVERED') AS completed_orders,
                       SUM(status='CANCELLED') AS cancelled_orders,
                       SUM(CASE WHEN payment_status='SUCCESS' THEN total ELSE 0 END)
                           AS total_revenue,
                       SUM(CASE WHEN payment_status='SUCCESS'
                                  AND DATE(created_at)=UTC_DATE()
                                THEN total ELSE 0 END) AS today_sales
                   FROM orders"""
            )
            summary = cursor.fetchone()
            cursor.execute(
                """SELECT DATE(created_at) AS period, SUM(total) AS amount, COUNT(*) AS count
                   FROM orders
                   WHERE payment_status='SUCCESS'
                     AND created_at >= UTC_DATE() - INTERVAL 6 DAY
                   GROUP BY DATE(created_at) ORDER BY period"""
            )
            daily_sales = cursor.fetchall()
            cursor.execute(
                """SELECT YEARWEEK(created_at, 3) AS period, SUM(total) AS amount,
                          COUNT(*) AS count
                   FROM orders
                   WHERE payment_status='SUCCESS'
                     AND created_at >= UTC_DATE() - INTERVAL 27 DAY
                   GROUP BY YEARWEEK(created_at, 3) ORDER BY period"""
            )
            weekly_sales = cursor.fetchall()
            cursor.execute(
                """SELECT DATE_FORMAT(created_at, '%Y-%m') AS period,
                          SUM(total) AS amount, COUNT(*) AS count
                   FROM orders
                   WHERE payment_status='SUCCESS'
                     AND created_at >= DATE_FORMAT(UTC_DATE() - INTERVAL 11 MONTH, '%Y-%m-01')
                   GROUP BY DATE_FORMAT(created_at, '%Y-%m')
                   ORDER BY period"""
            )
            monthly_sales = cursor.fetchall()
            cursor.execute(
                "SELECT items FROM orders WHERE payment_status='SUCCESS' ORDER BY id DESC"
            )
            paid_orders = cursor.fetchall()
            cursor.execute("SELECT * FROM orders ORDER BY id DESC LIMIT 10")
            recent_orders = [serialize_order(order) for order in cursor.fetchall()]
        finally:
            cursor.close()
    finally:
        connection.close()

    products = []
    try:
        response = requests.get(
            "http://products:5002/",
            headers={"Authorization": request.headers.get("Authorization", "")},
            timeout=5,
        )
        response.raise_for_status()
        catalog = response.json()
        if isinstance(catalog, list):
            products = catalog
    except (requests.RequestException, ValueError):
        app.logger.exception("Could not retrieve products for admin analytics")
        return jsonify(error="Product service is unavailable"), 503

    names = {int(product["id"]): product.get("name", f"Product #{product['id']}") for product in products}
    quantities = {}
    for order in paid_orders:
        items = order.get("items")
        try:
            items = json.loads(items) if isinstance(items, (str, bytes, bytearray)) else items
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            try:
                product_id = int(item["product_id"])
                quantities[product_id] = quantities.get(product_id, 0) + int(item["quantity"])
            except (KeyError, TypeError, ValueError):
                continue
    top_products = [
        {"product_id": product_id, "name": names.get(product_id, f"Product #{product_id}"), "quantity": quantity}
        for product_id, quantity in sorted(quantities.items(), key=lambda row: row[1], reverse=True)[:5]
    ]
    summary = {
        key: (float(value or 0) if key in {"total_revenue", "today_sales"} else int(value or 0))
        for key, value in summary.items()
    }
    summary["total_products"] = sum(
        product.get("status", "active") == "active" for product in products
    )
    return jsonify(
        summary=summary,
        daily_sales=[
            {
                "date": row["period"].isoformat() if hasattr(row["period"], "isoformat") else str(row["period"]),
                "amount": float(row["amount"] or 0),
                "orders": int(row["count"] or 0),
            }
            for row in daily_sales
        ],
        weekly_sales=[
            {
                "week": str(row["period"]),
                "amount": float(row["amount"] or 0),
                "orders": int(row["count"] or 0),
            }
            for row in weekly_sales
        ],
        monthly_sales=[
            {
                "month": str(row["period"]),
                "amount": float(row["amount"] or 0),
                "orders": int(row["count"] or 0),
            }
            for row in monthly_sales
        ],
        top_products=top_products,
        low_stock_products=[
            product for product in products
            if product.get("status", "active") == "active"
            and int(product.get("stock", 0)) <= low_stock_threshold
        ],
        recent_orders=recent_orders,
    )


@app.get("/<int:order_id>")
def order_details(order_id):
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401

    connection = db()
    try:
        cursor = connection.cursor(dictionary=True)
        try:
            if user.get("role") == "admin":
                cursor.execute("SELECT * FROM orders WHERE id=%s", (order_id,))
            else:
                cursor.execute(
                    "SELECT * FROM orders WHERE id=%s AND user_id=%s",
                    (order_id, user["sub"]),
                )
            order = cursor.fetchone()
            if order:
                order = serialize_order(order)
                cursor.execute(
                    """SELECT transaction_id, status, payment_method, created_at
                       FROM order_payments WHERE order_id=%s ORDER BY id DESC""",
                    (order_id,),
                )
                order["payments"] = cursor.fetchall()
        finally:
            cursor.close()
    finally:
        connection.close()

    if not order:
        return jsonify(error="Order not found"), 404
    return jsonify(order)


@app.post("/<int:order_id>/pay")
def pay_order(order_id):
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    method = data.get("payment_method", "simulation")
    if method != "simulation":
        return jsonify(error="Only the simulation payment method is available"), 400
    if not isinstance(data.get("simulate_failure", False), bool):
        return jsonify(error="simulate_failure must be a boolean"), 400

    connection = db()
    try:
        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT * FROM orders WHERE id=%s FOR UPDATE", (order_id,))
            order = cursor.fetchone()
            if not order or (
                user.get("role") != "admin"
                and str(order["user_id"]) != str(user.get("sub"))
            ):
                connection.rollback()
                return jsonify(error="Order not found"), 404
            if order["status"] == "CANCELLED":
                connection.rollback()
                return jsonify(error="Cancelled orders cannot be paid"), 409
            if order["payment_status"] == "SUCCESS":
                connection.rollback()
                return jsonify(error="Order is already paid"), 409
            try:
                response = requests.post(
                    "http://payments:5004/simulate",
                    json={
                        "order_ref": order["order_ref"],
                        "force_failure": data.get("simulate_failure", False),
                    },
                    headers={"Authorization": f"Bearer {service_token()}"},
                    timeout=5,
                )
                response.raise_for_status()
                payment = response.json()
            except (requests.RequestException, ValueError):
                connection.rollback()
                app.logger.exception("Payment simulation service is unavailable")
                return jsonify(error="Payment service is unavailable"), 503
            if (
                not isinstance(payment, dict)
                or payment.get("status") not in {"SUCCESS", "FAILED"}
                or not payment.get("transaction_id")
            ):
                connection.rollback()
                return jsonify(error="Payment service returned an invalid response"), 503
            cursor.execute(
                """INSERT INTO order_payments
                   (order_id, transaction_id, status, payment_method)
                   VALUES(%s,%s,%s,%s)""",
                (order_id, payment["transaction_id"], payment["status"], method),
            )
            cursor.execute(
                """UPDATE orders SET payment_status=%s, payment_method=%s
                   WHERE id=%s""",
                (payment["status"], method, order_id),
            )
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()

    try:
        event(
            {
                "event": f"PAYMENT_{payment['status']}",
                "order_ref": order["order_ref"],
                "user_id": order["user_id"],
                "transaction_id": payment["transaction_id"],
            }
        )
    except Exception:
        app.logger.exception("Could not publish payment event to RabbitMQ")
    return jsonify(
        **payment,
        message=(
            "Payment completed"
            if payment["status"] == "SUCCESS"
            else "Payment was declined by the simulation"
        ),
    ), 200 if payment["status"] == "SUCCESS" else 402


@app.patch("/<int:order_id>/status")
def update_order_status(order_id):
    actor = claims()
    if not actor:
        return jsonify(error="JWT required"), 401
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    requested_status = data.get("status")
    if requested_status not in {"PROCESSING", "SHIPPED", "DELIVERED", "CANCELLED"}:
        return jsonify(error="Unsupported order status"), 400
    is_admin = actor.get("role") == "admin"
    if not is_admin and requested_status != "CANCELLED":
        return jsonify(error="Only admins can change order status"), 403

    connection = db()
    try:
        connection.start_transaction()
        cursor = connection.cursor(dictionary=True)
        try:
            cursor.execute("SELECT * FROM orders WHERE id=%s FOR UPDATE", (order_id,))
            order = cursor.fetchone()
            if not order or (
                not is_admin and str(order["user_id"]) != str(actor.get("sub"))
            ):
                connection.rollback()
                return jsonify(error="Order not found"), 404
            current = order["status"]
            if current == requested_status:
                connection.rollback()
                return jsonify(id=order_id, status=current, message="Order already has this status")
            transitions = {
                "PENDING": {"PROCESSING", "CANCELLED"},
                "PROCESSING": {"SHIPPED", "CANCELLED"},
                "SHIPPED": {"DELIVERED"},
                "DELIVERED": set(),
                "CANCELLED": set(),
            }
            if requested_status not in transitions.get(current, set()):
                connection.rollback()
                return jsonify(error=f"Cannot change order status from {current} to {requested_status}"), 409
            if not is_admin and (current != "PENDING" or requested_status != "CANCELLED"):
                connection.rollback()
                return jsonify(error="Customers may only cancel pending orders"), 403
            if requested_status == "CANCELLED":
                if order["payment_status"] == "SUCCESS":
                    connection.rollback()
                    return jsonify(error="Paid orders require a refund workflow before cancellation"), 409
                if order.get("inventory_reserved"):
                    try:
                        items = json.loads(order["items"]) if isinstance(order["items"], (str, bytes, bytearray)) else order["items"]
                        if not isinstance(items, list):
                            raise ValueError("Order inventory snapshot is invalid")
                        restore_reservations(order["order_ref"], items)
                    except (InventoryServiceError, json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError) as error:
                        connection.rollback()
                        if isinstance(error, InventoryServiceError):
                            return jsonify(error=str(error)), error.status_code
                        app.logger.exception("Could not restore inventory for cancelled order %s", order_id)
                        return jsonify(error="Order inventory could not be restored"), 503
            if requested_status == "CANCELLED":
                cursor.execute(
                    "UPDATE orders SET status=%s, inventory_reserved=0 WHERE id=%s",
                    (requested_status, order_id),
                )
            else:
                cursor.execute(
                    "UPDATE orders SET status=%s WHERE id=%s",
                    (requested_status, order_id),
                )
            connection.commit()
        finally:
            cursor.close()
    finally:
        connection.close()

    try:
        event(
            {
                "event": f"ORDER_{requested_status}",
                "order_ref": order["order_ref"],
                "user_id": order["user_id"],
            }
        )
    except Exception:
        app.logger.exception("Could not publish order status event")
    return jsonify(id=order_id, status=requested_status)


@app.post("/")
def create():
    user = claims()
    if not user:
        return jsonify(error="JWT required"), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return jsonify(error="A non-empty items list is required"), 400

    try:
        response = requests.get("http://products:5002/", timeout=5)
        response.raise_for_status()
        products = response.json()
    except (requests.RequestException, ValueError):
        app.logger.exception("Could not retrieve products while creating an order")
        return jsonify(error="Product service is unavailable"), 503
    if not isinstance(products, list):
        return jsonify(error="Product service returned invalid catalog data"), 503

    try:
        catalog = {int(product["id"]): product for product in products}
    except (KeyError, TypeError, ValueError):
        app.logger.error("Product service returned invalid catalog data")
        return jsonify(error="Product service returned invalid catalog data"), 503
    order_items = []
    seen_product_ids = set()
    total = Decimal("0.00")
    for item in items:
        if not isinstance(item, dict):
            return jsonify(error="Each order item must be an object"), 400
        try:
            product_id = item["product_id"]
            quantity = item.get("quantity", 1)
            if isinstance(product_id, bool) or isinstance(quantity, bool):
                raise ValueError
            if isinstance(product_id, float) and not product_id.is_integer():
                raise ValueError
            product_id = int(product_id)
            quantity = int(quantity)
            if isinstance(item.get("quantity", 1), float) and not item["quantity"].is_integer():
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return jsonify(error="Each item requires a valid product_id and quantity"), 400
        if product_id < 1 or quantity < 1:
            return jsonify(error="Product IDs and quantities must be positive"), 400
        if product_id in seen_product_ids:
            return jsonify(error="A product may only appear once per order"), 400
        seen_product_ids.add(product_id)

        product = catalog.get(product_id)
        if not product:
            return jsonify(error=f"Product {product_id} was not found"), 400
        try:
            stock = int(product["stock"])
            unit_price = Decimal(str(product["price"]))
        except (KeyError, TypeError, ValueError):
            app.logger.error("Product service returned incomplete product data")
            return jsonify(error="Product service returned invalid catalog data"), 503
        except InvalidOperation:
            app.logger.error("Product service returned an invalid product price")
            return jsonify(error="Product service returned invalid catalog data"), 503
        if not unit_price.is_finite() or unit_price < 0 or stock < 0:
            app.logger.error("Product service returned invalid price or stock values")
            return jsonify(error="Product service returned invalid catalog data"), 503
        if quantity > stock:
            unit = "unit" if stock == 1 else "units"
            return jsonify(
                error=f"Only {stock} {unit} of {product['name']} are currently available"
            ), 409

        line_total = (unit_price * quantity).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        total += line_total
        order_items.append(
            {
                "product_id": product_id,
                "name": product["name"],
                "quantity": quantity,
                "unit_price": float(unit_price.quantize(Decimal("0.01"))),
                "line_total": float(line_total),
            }
        )

    total = total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    order_ref = str(uuid.uuid4())
    reserved = []
    try:
        for item in order_items:
            adjust_inventory(
                f"{order_ref}:reserve:{item['product_id']}",
                item["product_id"],
                -item["quantity"],
            )
            reserved.append(item)
    except InventoryServiceError as error:
        for item in reserved:
            try:
                adjust_inventory(
                    f"{order_ref}:release:{item['product_id']}",
                    item["product_id"],
                    item["quantity"],
                )
            except InventoryServiceError:
                app.logger.exception("Could not release partial inventory reservation")
        return jsonify(error=str(error)), error.status_code

    connection = None
    try:
        connection = db()
        cursor = connection.cursor()
        try:
            cursor.execute(
                """INSERT INTO orders
                   (order_ref,user_id,items,total,status,payment_status,inventory_reserved)
                   VALUES(%s,%s,%s,%s,'PENDING','UNPAID',1)""",
                (order_ref, user["sub"], json.dumps(order_items), total),
            )
            connection.commit()
            order_id = cursor.lastrowid
        finally:
            cursor.close()
    except mysql.connector.Error:
        for item in reserved:
            try:
                adjust_inventory(
                    f"{order_ref}:release:{item['product_id']}",
                    item["product_id"],
                    item["quantity"],
                )
            except InventoryServiceError:
                app.logger.exception("Could not release inventory after order insert failure")
        raise
    finally:
        if connection:
            connection.close()

    try:
        event(
            {
                "event": "ORDER_CREATED",
                "order_ref": order_ref,
                "user_id": user["sub"],
                "total": total,
            }
        )
    except Exception:
        app.logger.exception("Could not publish order event to RabbitMQ")
    return jsonify(
        id=order_id,
        order_ref=order_ref,
        total=float(total),
        status="PENDING",
    ), 201


def initialize_database():
    for attempt in range(30):
        connection = None
        cursor = None
        try:
            connection = db()
            cursor = connection.cursor()
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS orders(
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    order_ref VARCHAR(36),
                    user_id VARCHAR(40),
                    items JSON,
                    total DECIMAL(10,2),
                    status VARCHAR(30),
                    payment_status VARCHAR(20) NOT NULL DEFAULT 'UNPAID',
                    payment_method VARCHAR(50),
                    inventory_reserved TINYINT(1) NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )"""
            )
            cursor.execute("SHOW COLUMNS FROM orders")
            columns = {row[0] for row in cursor.fetchall()}
            if "payment_status" not in columns:
                cursor.execute(
                    "ALTER TABLE orders ADD COLUMN payment_status VARCHAR(20) NOT NULL DEFAULT 'UNPAID'"
                )
            if "payment_method" not in columns:
                cursor.execute("ALTER TABLE orders ADD COLUMN payment_method VARCHAR(50)")
            if "inventory_reserved" not in columns:
                cursor.execute(
                    "ALTER TABLE orders ADD COLUMN inventory_reserved TINYINT(1) NOT NULL DEFAULT 0"
                )
            cursor.execute(
                """CREATE TABLE IF NOT EXISTS order_payments(
                    id BIGINT AUTO_INCREMENT PRIMARY KEY,
                    order_id INT NOT NULL,
                    transaction_id VARCHAR(36) NOT NULL UNIQUE,
                    status VARCHAR(20) NOT NULL,
                    payment_method VARCHAR(50) NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    INDEX order_payments_order_id (order_id)
                )"""
            )
            connection.commit()
            return
        except mysql.connector.Error:
            app.logger.exception("Orders database initialization failed")
            if attempt == 29:
                raise
            time.sleep(2)
        finally:
            if cursor:
                cursor.close()
            if connection:
                connection.close()


if __name__ == "__main__":
    initialize_database()
    app.run(host="0.0.0.0", port=5003)
