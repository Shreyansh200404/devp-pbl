import json
import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

from services.orders import app as orders_module
from services.products import app as products_module


class CommerceApiTests(unittest.TestCase):
    def setUp(self):
        products_module.app.config["TESTING"] = True
        orders_module.app.config["TESTING"] = True
        self.products = products_module.app.test_client()
        self.orders = orders_module.app.test_client()

    def test_product_update_is_admin_only_and_invalidates_cache(self):
        payload = {
            "name": "Updated item",
            "description": "Revised description",
            "price": 14.5,
            "stock": 7,
        }
        with patch.object(
            products_module, "claims", return_value={"role": "customer"}
        ), patch.object(products_module, "db") as database:
            response = self.products.put("/42", json=payload)
        self.assertEqual(response.status_code, 403)
        database.assert_not_called()

        connection = Mock()
        connection.cursor.return_value.rowcount = 1
        with patch.object(
            products_module, "claims", return_value={"role": "admin"}
        ), patch.object(products_module, "db", return_value=connection), patch.object(
            products_module.cache, "delete"
        ) as delete, patch.object(products_module, "publish_event"):
            response = self.products.put("/42", json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["id"], 42)
        connection.cursor.return_value.execute.assert_called_once_with(
            "UPDATE products\n                   SET name=%s, description=%s, price=%s, stock=%s,\n                       category=%s, status=%s\n                   WHERE id=%s",
            (
                "Updated item",
                "Revised description",
                Decimal("14.5"),
                7,
                "General",
                "active",
                42,
            ),
        )
        delete.assert_called_once_with("products")

    def test_product_delete_returns_not_found_for_missing_id(self):
        connection = Mock()
        connection.cursor.return_value.rowcount = 0
        connection.cursor.return_value.fetchone.return_value = None
        with patch.object(
            products_module, "claims", return_value={"role": "admin"}
        ), patch.object(products_module, "db", return_value=connection), patch.object(
            products_module.cache, "delete"
        ) as delete:
            response = self.products.delete("/404")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json()["error"], "Product not found")
        delete.assert_not_called()

    def test_product_update_accepts_an_unchanged_existing_row(self):
        connection = Mock()
        connection.cursor.return_value.rowcount = 0
        connection.cursor.return_value.fetchone.return_value = {"id": 42}
        with patch.object(
            products_module, "claims", return_value={"role": "admin"}
        ), patch.object(products_module, "db", return_value=connection), patch.object(
            products_module.cache, "delete"
        ), patch.object(products_module, "publish_event"):
            response = self.products.put(
                "/42",
                json={
                    "name": "Existing item",
                    "description": "",
                    "price": 14.5,
                    "stock": 7,
                    "category": "General",
                    "status": "active",
                },
            )
        self.assertEqual(response.status_code, 200)

    def test_inventory_adjustment_is_internal_and_idempotent(self):
        connection = Mock()
        connection.cursor.return_value.fetchone.side_effect = [
            {"stock": 5, "status": "active"},
            None,
        ]
        with patch.object(products_module, "internal_orders_service", return_value=None):
            response = self.products.post(
                "/internal/inventory/adjust",
                json={"reference": "order-ref:reserve:8", "product_id": 8, "quantity": -2},
            )
        self.assertEqual(response.status_code, 403)

        with patch.object(
            products_module, "internal_orders_service", return_value={"sub": "orders-service"}
        ), patch.object(products_module, "db", return_value=connection), patch.object(
            products_module.cache, "delete"
        ) as delete, patch.object(products_module, "publish_inventory_event"):
            response = self.products.post(
                "/internal/inventory/adjust",
                json={"reference": "order-ref:reserve:8", "product_id": 8, "quantity": -2},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"product_id": 8, "stock": 3, "applied": True})
        delete.assert_called_once_with("products")

    def test_order_creation_uses_catalog_price_and_stores_item_snapshot(self):
        connection = Mock()
        connection.cursor.return_value.lastrowid = 23
        catalog_response = Mock()
        catalog_response.json.return_value = [
            {"id": 8, "name": "Notebook", "price": "12.50", "stock": 3}
        ]
        with patch.object(
            orders_module, "claims", return_value={"sub": "17", "role": "customer"}
        ), patch.object(orders_module.requests, "get", return_value=catalog_response), patch.object(
            orders_module, "db", return_value=connection
        ), patch.object(orders_module, "adjust_inventory") as adjust, patch.object(
            orders_module, "event"
        ) as publish:
            response = self.orders.post(
                "/", json={"items": [{"product_id": 8, "quantity": 2}]}
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["id"], 23)
        self.assertEqual(response.get_json()["total"], 25.0)
        adjust.assert_called_once_with(
            unittest.mock.ANY,
            8,
            -2,
        )
        saved_items = json.loads(connection.cursor.return_value.execute.call_args.args[1][2])
        self.assertEqual(
            saved_items,
            [
                {
                    "product_id": 8,
                    "name": "Notebook",
                    "quantity": 2,
                    "unit_price": 12.5,
                    "line_total": 25.0,
                }
            ],
        )
        publish.assert_called_once()

    def test_order_creation_rejects_quantity_above_current_stock(self):
        catalog_response = Mock()
        catalog_response.json.return_value = [
            {"id": 8, "name": "Notebook", "price": "12.50", "stock": 1}
        ]
        with patch.object(
            orders_module, "claims", return_value={"sub": "17", "role": "customer"}
        ), patch.object(orders_module.requests, "get", return_value=catalog_response), patch.object(
            orders_module, "db"
        ) as database, patch.object(orders_module, "adjust_inventory") as adjust:
            response = self.orders.post(
                "/", json={"items": [{"product_id": 8, "quantity": 2}]}
            )
        self.assertEqual(response.status_code, 409)
        self.assertIn("Only 1 unit", response.get_json()["error"])
        database.assert_not_called()
        adjust.assert_not_called()

    def test_order_details_query_is_scoped_to_the_current_user(self):
        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = None
        with patch.object(
            orders_module, "claims", return_value={"sub": "17", "role": "customer"}
        ), patch.object(orders_module, "db", return_value=connection):
            response = self.orders.get("/23")
        self.assertEqual(response.status_code, 404)
        connection.cursor.return_value.execute.assert_called_once_with(
            "SELECT * FROM orders WHERE id=%s AND user_id=%s", (23, "17")
        )

    def test_customer_can_only_cancel_own_pending_order_and_restores_inventory(self):
        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = {
            "id": 23,
            "user_id": "17",
            "order_ref": "order-ref",
            "items": json.dumps([{"product_id": 8, "quantity": 2}]),
            "status": "PENDING",
            "payment_status": "UNPAID",
            "inventory_reserved": 1,
        }
        with patch.object(
            orders_module, "claims", return_value={"sub": "17", "role": "customer"}
        ), patch.object(orders_module, "db", return_value=connection), patch.object(
            orders_module, "restore_reservations"
        ) as restore, patch.object(orders_module, "event"):
            response = self.orders.patch("/23/status", json={"status": "CANCELLED"})
        self.assertEqual(response.status_code, 200)
        restore.assert_called_once()
        connection.cursor.return_value.execute.assert_any_call(
            "UPDATE orders SET status=%s, inventory_reserved=0 WHERE id=%s",
            ("CANCELLED", 23),
        )

    def test_paid_order_cannot_be_cancelled_without_refund_support(self):
        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = {
            "id": 23,
            "user_id": "17",
            "order_ref": "order-ref",
            "items": "[]",
            "status": "PENDING",
            "payment_status": "SUCCESS",
            "inventory_reserved": 1,
        }
        with patch.object(
            orders_module, "claims", return_value={"sub": "17", "role": "customer"}
        ), patch.object(orders_module, "db", return_value=connection), patch.object(
            orders_module, "restore_reservations"
        ) as restore:
            response = self.orders.patch("/23/status", json={"status": "CANCELLED"})
        self.assertEqual(response.status_code, 409)
        restore.assert_not_called()

    def test_payment_attempts_are_saved_for_success_and_simulated_failure(self):
        order = {
            "id": 23,
            "user_id": "17",
            "order_ref": "order-ref",
            "status": "PENDING",
            "payment_status": "UNPAID",
        }
        for payment_status, expected_code in (("SUCCESS", 200), ("FAILED", 402)):
            with self.subTest(payment_status=payment_status):
                connection = Mock()
                connection.cursor.return_value.fetchone.return_value = order
                payment_response = Mock()
                payment_response.json.return_value = {
                    "transaction_id": f"transaction-{payment_status}",
                    "status": payment_status,
                    "order_ref": "order-ref",
                }
                with patch.object(
                    orders_module, "claims", return_value={"sub": "17", "role": "customer"}
                ), patch.object(
                    orders_module, "db", return_value=connection
                ), patch.object(
                    orders_module.requests, "post", return_value=payment_response
                ), patch.object(orders_module, "event") as publish:
                    response = self.orders.post(
                        "/23/pay",
                        json={
                            "payment_method": "simulation",
                            "simulate_failure": payment_status == "FAILED",
                        },
                    )

                self.assertEqual(response.status_code, expected_code)
                self.assertEqual(response.get_json()["status"], payment_status)
                connection.cursor.return_value.execute.assert_any_call(
                    """INSERT INTO order_payments
                   (order_id, transaction_id, status, payment_method)
                   VALUES(%s,%s,%s,%s)""",
                    (23, f"transaction-{payment_status}", payment_status, "simulation"),
                )
                connection.commit.assert_called_once()
                publish.assert_called_once()

    def test_processing_transition_keeps_reservation_for_later_cancellation(self):
        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = {
            "id": 23,
            "user_id": "17",
            "order_ref": "order-ref",
            "items": "[]",
            "status": "PENDING",
            "payment_status": "UNPAID",
            "inventory_reserved": 1,
        }
        with patch.object(
            orders_module, "claims", return_value={"sub": "4", "role": "admin"}
        ), patch.object(orders_module, "db", return_value=connection), patch.object(
            orders_module, "event"
        ):
            response = self.orders.patch("/23/status", json={"status": "PROCESSING"})
        self.assertEqual(response.status_code, 200)
        connection.cursor.return_value.execute.assert_any_call(
            "UPDATE orders SET status=%s WHERE id=%s", ("PROCESSING", 23)
        )


if __name__ == "__main__":
    unittest.main()
