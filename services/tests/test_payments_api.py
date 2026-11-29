import unittest
from datetime import datetime, timedelta, timezone

import jwt

from services.payments import app as payments_module


class PaymentsApiTests(unittest.TestCase):
    def setUp(self):
        payments_module.app.config["TESTING"] = True
        self.client = payments_module.app.test_client()
        self.token = jwt.encode(
            {
                "sub": "orders-service",
                "role": "service",
                "exp": datetime.now(timezone.utc) + timedelta(minutes=2),
            },
            payments_module.SECRET,
            algorithm="HS256",
        )

    def test_simulation_requires_orders_service_authorization(self):
        response = self.client.post("/simulate", json={"order_ref": "order-ref"})
        self.assertEqual(response.status_code, 403)

    def test_simulation_returns_success_or_failure_without_real_payment(self):
        headers = {"Authorization": f"Bearer {self.token}"}
        response = self.client.post(
            "/simulate", json={"order_ref": "order-ref"}, headers=headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "SUCCESS")
        self.assertIn("Simulation only", response.get_json()["note"])

        response = self.client.post(
            "/simulate",
            json={"order_ref": "order-ref", "force_failure": True},
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "FAILED")


if __name__ == "__main__":
    unittest.main()
