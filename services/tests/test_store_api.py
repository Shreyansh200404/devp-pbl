import json
import unittest
from unittest.mock import Mock, patch

import mysql.connector
from werkzeug.security import generate_password_hash

from services.auth import app as auth_module
from services.products import app as products_module


class StoreApiTests(unittest.TestCase):
    def setUp(self):
        auth_module.app.config["TESTING"] = True
        products_module.app.config["TESTING"] = True
        self.auth = auth_module.app.test_client()
        self.products = products_module.app.test_client()

    def test_auth_register_and_login_return_json(self):
        connection = Mock()
        with patch.object(auth_module, "db", return_value=connection), patch.object(
            auth_module, "publish_event"
        ):
            response = self.auth.post(
                "/register",
                json={"email": "customer@example.test", "password": "password123"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["message"], "Registered")
        connection.cursor.return_value.execute.assert_called_once()

        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = {
            "id": 17,
            "email": "customer@example.test",
            "password_hash": generate_password_hash("password123"),
            "role": "customer",
        }
        with patch.object(auth_module, "db", return_value=connection), patch.object(
            auth_module, "publish_event"
        ):
            response = self.auth.post(
                "/login",
                json={"email": "customer@example.test", "password": "password123"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["access_token"])
        self.assertEqual(response.get_json()["user"]["role"], "customer")

    def test_auth_database_failure_is_json(self):
        with patch.object(
            auth_module, "db", side_effect=mysql.connector.ProgrammingError("denied")
        ):
            response = self.auth.post(
                "/login",
                json={"email": "customer@example.test", "password": "password123"},
            )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {"error": "Database unavailable"})

    def test_auth_http_error_is_json(self):
        response = self.auth.get("/not-an-auth-route")
        self.assertEqual(response.status_code, 404)
        self.assertIsInstance(response.get_json()["error"], str)

    def test_auth_admin_user_listing_and_role_change_require_admin(self):
        with patch.object(auth_module, "is_admin", return_value=None):
            response = self.auth.get("/users")
        self.assertEqual(response.status_code, 403)

        connection = Mock()
        connection.cursor.return_value.fetchall.return_value = [
            {"id": 17, "email": "customer@example.test", "role": "customer"}
        ]
        with patch.object(
            auth_module, "is_admin", return_value={"sub": "4", "role": "admin"}
        ), patch.object(auth_module, "db", return_value=connection):
            response = self.auth.get("/users")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()[0]["email"], "customer@example.test")

        connection = Mock()
        connection.cursor.return_value.fetchone.return_value = {
            "id": 17,
            "role": "customer",
        }
        with patch.object(
            auth_module, "is_admin", return_value={"sub": "4", "role": "admin"}
        ), patch.object(auth_module, "db", return_value=connection):
            response = self.auth.patch("/users/17/role", json={"role": "admin"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["role"], "admin")

    def test_product_listing_cache_response_is_json(self):
        with patch.object(products_module.cache, "get", return_value="[]"):
            response = self.products.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), [])

    def test_admin_catalog_does_not_replace_public_product_cache(self):
        connection = Mock()
        connection.cursor.return_value.fetchall.return_value = [
            {"id": 42, "name": "Archived item", "status": "inactive"}
        ]
        with patch.object(
            products_module, "claims", return_value={"role": "admin"}
        ), patch.object(
            products_module, "db", return_value=connection
        ), patch.object(
            products_module.cache, "get", return_value=None
        ), patch.object(products_module.cache, "setex") as setex:
            response = self.products.get("/", headers={"Authorization": "Bearer admin"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()[0]["status"], "inactive")
        setex.assert_not_called()

    def test_product_database_failure_is_json(self):
        with patch.object(products_module.cache, "get", return_value=None), patch.object(
            products_module,
            "db",
            side_effect=mysql.connector.ProgrammingError("denied"),
        ):
            response = self.products.get("/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json(), {"error": "Database unavailable"})

    def test_admin_can_add_product_and_invalidate_cache(self):
        connection = Mock()
        connection.cursor.return_value.lastrowid = 42
        with patch.object(
            products_module, "claims", return_value={"role": "admin"}
        ), patch.object(products_module, "db", return_value=connection), patch.object(
            products_module.cache, "delete"
        ) as delete:
            response = self.products.post(
                "/",
                json={"name": "Test Product", "price": "12.5", "stock": "3"},
            )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json(), {"id": 42})
        delete.assert_called_once_with("products")

    def test_product_invalid_http_and_validation_errors_are_json(self):
        response = self.products.post(
            "/", data=json.dumps({"name": "bad"}), content_type="application/json",
            headers={"Authorization": "Bearer invalid"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.get_json(), {"error": "JWT required"})

        with patch.object(
            products_module, "claims", return_value={"role": "admin"}
        ):
            response = self.products.post("/", json={"name": "", "price": 1, "stock": 0})
        self.assertEqual(response.status_code, 400)
        self.assertIsInstance(response.get_json()["error"], str)


if __name__ == "__main__":
    unittest.main()
