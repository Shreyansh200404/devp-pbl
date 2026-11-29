import json
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from services.notifications import worker as worker_module
from services.notifications.worker import broker_connected, health_app


class NotificationHealthTests(unittest.TestCase):
    def setUp(self):
        self.client = health_app.test_client()
        broker_connected.clear()

    def tearDown(self):
        broker_connected.clear()

    def test_worker_is_unhealthy_until_broker_connection_is_ready(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.get_json()["status"], "waiting_for_broker")

    def test_worker_becomes_healthy_after_broker_connection(self):
        broker_connected.set()
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "ok")

    def test_repeated_delivery_of_an_event_is_processed_once(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(
            worker_module, "EVENT_DATABASE", os.path.join(directory, "events.sqlite3")
        ):
            worker_module.initialize_event_database()
            channel = Mock()
            method = SimpleNamespace(delivery_tag=7)
            body = json.dumps(
                {
                    "event": "ORDER_CREATED",
                    "event_id": "event-123",
                    "order_ref": "order-ref",
                }
            ).encode()
            with patch("builtins.print") as print_event:
                worker_module.handle_order_event(channel, method, None, body)
                worker_module.handle_order_event(channel, method, None, body)
            print_event.assert_called_once()
            self.assertEqual(channel.basic_ack.call_count, 2)


if __name__ == "__main__":
    unittest.main()
