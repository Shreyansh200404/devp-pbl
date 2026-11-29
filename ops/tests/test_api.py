import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import docker

os.environ["OPS_API_TOKEN"] = "test-token-with-at-least-32-characters"

from ops import app as ops_module
from ops.app import app, cpu_cores, memory_bytes


class OperationsApiTests(unittest.TestCase):
    def setUp(self):
        app.config["TESTING"] = True
        self.client = app.test_client()
        self.headers = {"Authorization": "Bearer test-token-with-at-least-32-characters"}
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        database_patch = patch(
            "ops.app.DATABASE", os.path.join(self.temp_dir.name, "deployments.sqlite3")
        )
        database_patch.start()
        self.addCleanup(database_patch.stop)
        ops_module.initialize_db()

    def test_health_is_available_without_operations_token(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["status"], "ok")

    def test_operations_api_requires_bearer_token(self):
        response = self.client.get("/api/ops/overview")
        self.assertEqual(response.status_code, 401)

    def test_operations_api_rejects_invalid_bearer_token(self):
        response = self.client.get(
            "/api/ops/overview", headers={"Authorization": "Bearer invalid"}
        )
        self.assertEqual(response.status_code, 401)

    @patch("ops.app.recent_history", return_value=[])
    @patch("ops.app.docker_client")
    def test_overview_returns_runtime_and_service_data(self, docker_client, recent_history):
        docker_client.return_value.containers.list.return_value = []
        response = self.client.get("/api/ops/overview", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["runtime"], "docker")
        self.assertEqual(response.get_json()["services"], [])

    def test_docker_client_uses_mounted_socket_and_negotiates_api_version(self):
        with patch.dict(
            os.environ,
            {"DOCKER_HOST": "unix:///var/run/docker.sock", "DOCKER_API_VERSION": "1.7"},
        ), patch("ops.app.docker.DockerClient") as docker_client:
            ops_module.docker_client()
        docker_client.assert_called_once_with(
            base_url="unix:///var/run/docker.sock", version="auto"
        )

    def test_compose_container_lookup_filters_project_and_service_labels(self):
        client = Mock()
        containers = [Mock()]
        client.containers.list.return_value = containers

        result = ops_module.compose_containers(client, "orders")

        self.assertEqual(result, containers)
        client.containers.list.assert_called_once_with(
            all=True,
            filters={
                "label": [
                    f"com.docker.compose.project={ops_module.PROJECT}",
                    "com.docker.compose.service=orders",
                ]
            },
        )

    def test_image_id_for_inspects_only_a_valid_image_id(self):
        image_id = f"sha256:{'a' * 64}"
        container = Mock()
        container.attrs = {"Image": image_id}
        container.image.id = image_id
        container.name = "project12-advanced-auth-1"
        client = Mock()

        with patch("ops.app.compose_containers", return_value=[container]):
            self.assertEqual(ops_module.image_id_for(client, "auth"), image_id)

        container.reload.assert_called_once_with()
        client.images.get.assert_not_called()

    def test_image_snapshot_falls_back_to_compose_config_image_on_image_404(self):
        image_id = f"sha256:{'c' * 64}"

        class Container:
            name = "project12-advanced-auth-1"
            attrs = {
                "Image": f"sha256:{'a' * 64}",
                "Config": {"Image": "project12-advanced-auth:local"},
            }
            labels = {"com.docker.compose.image": f"sha256:{'b' * 64}"}

            def reload(self):
                return None

            @property
            def image(self):
                raise docker.errors.ImageNotFound("image not found")

        client = Mock()
        client.images.get.return_value.id = image_id

        with patch("ops.app.compose_containers", return_value=[Container()]):
            snapshot = ops_module.image_snapshot_for(client, "auth")

        self.assertEqual(snapshot["image_id"], image_id)
        self.assertEqual(snapshot["config_image"], "project12-advanced-auth:local")
        client.images.get.assert_called_once_with("project12-advanced-auth:local")

    def test_rollback_uses_configured_tag_when_previous_image_id_is_missing(self):
        image_id = f"sha256:{'a' * 64}"
        client = Mock()
        fallback_image = Mock()
        client.images.get.side_effect = [
            docker.errors.ImageNotFound("image ID missing"),
            fallback_image,
        ]
        with patch("ops.app.docker_client", return_value=client):
            ops_module.tag_snapshot_image(
                client,
                json.dumps(
                    {
                        "image_id": image_id,
                        "config_image": "project12-advanced-auth:local",
                    }
                ),
                "project12-advanced-auth:local",
            )
        self.assertEqual(
            [call.args[0] for call in client.images.get.call_args_list],
            [image_id, "project12-advanced-auth:local"],
        )
        fallback_image.tag.assert_called_once_with(
            "project12-advanced-auth", tag="local"
        )

    def test_image_id_for_returns_none_if_no_inspectable_image_is_available(self):
        container = Mock()
        container.attrs = {"Image": "not-an-image-id", "Config": {"Image": None}}
        container.labels = {}
        container.image.id = "not-an-image-id"
        client = Mock()

        with patch("ops.app.compose_containers", return_value=[container]):
            self.assertIsNone(ops_module.image_id_for(client, "auth"))

        client.images.get.assert_not_called()

    def test_action_rejects_monitor_only_services(self):
        for service in ("mysql", "rabbitmq", "redis"):
            with self.subTest(service=service):
                response = self.client.post(
                    "/api/ops/actions",
                    headers=self.headers,
                    json={"action": "restart", "service": service},
                )
                self.assertEqual(response.status_code, 400)

    def test_action_rejects_unsupported_action(self):
        response = self.client.post(
            "/api/ops/actions",
            headers=self.headers,
            json={"action": "delete", "service": "auth"},
        )
        self.assertEqual(response.status_code, 400)

    def test_action_is_queued_and_recorded_in_history(self):
        for action in ("restart", "stop"):
            with self.subTest(action=action), patch(
                "ops.app.docker_client"
            ) as docker_client, patch(
                "ops.app.image_snapshot_for"
            ) as image_snapshot, patch("ops.app.threading.Thread") as thread:
                response = self.client.post(
                    "/api/ops/actions",
                    headers=self.headers,
                    json={"action": action, "service": "auth"},
                )

                self.assertEqual(response.status_code, 202)
                self.assertEqual(response.get_json()["operation"]["status"], "queued")
                thread.return_value.start.assert_called_once_with()
                docker_client.assert_not_called()
                image_snapshot.assert_not_called()
                operation = next(
                    row
                    for row in ops_module.recent_history()
                    if row["id"] == response.get_json()["operation"]["id"]
                )
                with ops_module.database() as connection:
                    before_image = connection.execute(
                        "SELECT before_image FROM deployments WHERE id=?",
                        (operation["id"],),
                    ).fetchone()["before_image"]
                self.assertIsNone(before_image)

    def test_deploy_persists_immutable_before_image_snapshot(self):
        image_id = f"sha256:{'d' * 64}"
        snapshot = {
            "image_id": image_id,
            "config_image": "project12-advanced-auth:local",
            "compose_image": image_id,
            "container_image": f"sha256:{'a' * 64}",
        }
        client = Mock()
        with patch("ops.app.docker_client", return_value=client), patch(
            "ops.app.image_snapshot_for", return_value=snapshot
        ) as snapshot_for, patch("ops.app.threading.Thread") as thread:
            operation_id = ops_module.enqueue_action("auth", "deploy")

        with ops_module.database() as connection:
            before_image = connection.execute(
                "SELECT before_image FROM deployments WHERE id=?", (operation_id,)
            ).fetchone()["before_image"]
        self.assertEqual(json.loads(before_image), snapshot)
        snapshot_for.assert_called_once_with(client, "auth")
        self.assertEqual(thread.call_args.kwargs["args"][3], None)

    def test_action_worker_records_success_and_failure(self):
        image_id = f"sha256:{'b' * 64}"
        client = Mock()
        client.images.get.return_value.tag.return_value = True

        for action in ("restart", "stop", "deploy", "rollback"):
            with self.subTest(action=action):
                client = Mock()
                client.images.get.return_value.tag.return_value = True
                container = Mock()
                container.status = "running"
                container.attrs = {
                    "Config": {"Image": "project12-advanced-auth:local"}
                }
                with ops_module.database() as connection:
                    cursor = connection.execute(
                        """INSERT INTO deployments
                           (service, action, status, message, before_image, created_at, updated_at)
                           VALUES (?, ?, 'queued', '', ?, 'now', 'now')""",
                        ("auth", action, image_id),
                    )
                    operation_id = cursor.lastrowid

                with patch("ops.app.docker_client", return_value=client), patch(
                    "ops.app.compose_containers", return_value=[container]
                ), patch(
                    "ops.app.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0, stdout="completed"),
                ) as compose_run:
                    ops_module.run_action(
                        operation_id,
                        "auth",
                        action,
                        json.dumps(
                            {
                                "image_id": image_id,
                                "config_image": "project12-advanced-auth:local",
                            }
                        )
                        if action == "rollback"
                        else None,
                    )

                operation = next(
                    row for row in ops_module.recent_history() if row["id"] == operation_id
                )
                self.assertEqual(operation["status"], "succeeded")
                if action == "restart":
                    container.restart.assert_called_once_with(timeout=10)
                    client.images.get.assert_not_called()
                elif action == "stop":
                    container.reload.assert_called_once_with()
                    container.stop.assert_called_once_with(timeout=10)
                    client.images.get.assert_not_called()
                else:
                    compose_run.assert_called_once()
                    if action == "rollback":
                        client.images.get.assert_called_once_with(image_id)
                        client.images.get.return_value.tag.assert_called_once_with(
                            "project12-advanced-auth", tag="local"
                        )

        with ops_module.database() as connection:
            cursor = connection.execute(
                """INSERT INTO deployments
                   (service, action, status, message, created_at, updated_at)
                   VALUES ('auth', 'deploy', 'queued', '', 'now', 'now')"""
            )
            operation_id = cursor.lastrowid
        with patch("ops.app.docker_client", return_value=client), patch(
            "ops.app.compose_containers", return_value=[]
        ), patch(
            "ops.app.subprocess.run",
            side_effect=subprocess.CalledProcessError(1, ["docker", "compose"], stderr="compose failed"),
        ):
            ops_module.run_action(operation_id, "auth", "deploy", None)
        failed_operation = next(
            row for row in ops_module.recent_history() if row["id"] == operation_id
        )
        self.assertEqual(failed_operation["status"], "failed")
        self.assertIn("compose failed", failed_operation["message"])

    def test_kubernetes_resource_quantities_are_normalized(self):
        self.assertAlmostEqual(cpu_cores("250m"), 0.25)
        self.assertAlmostEqual(cpu_cores("500000n"), 0.0005)
        self.assertEqual(memory_bytes("2Mi"), 2 * 1024 * 1024)
        self.assertEqual(memory_bytes("1G"), 1_000_000_000)


if __name__ == "__main__":
    unittest.main()
