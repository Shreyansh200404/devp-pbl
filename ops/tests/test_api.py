import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

import docker
from kubernetes.client.rest import ApiException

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

    def test_alertmanager_webhook_records_and_updates_alert_status(self):
        alert = {
            "fingerprint": "cpu-alert-1",
            "status": "firing",
            "labels": {
                "alertname": "HighHostCpu",
                "service": "host",
                "severity": "warning",
            },
            "annotations": {"summary": "Host CPU is high"},
            "startsAt": "2026-12-06T10:00:00Z",
            "endsAt": "0001-01-01T00:00:00Z",
        }
        response = self.client.post("/internal/alerts", json={"alerts": [alert]})
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.get_json(), {"accepted": 1})
        self.assertEqual(ops_module.recent_alerts()[0]["status"], "firing")

        alert["status"] = "resolved"
        response = self.client.post("/internal/alerts", json={"alerts": [alert]})
        self.assertEqual(response.status_code, 202)
        alerts = ops_module.recent_alerts()
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["status"], "resolved")
        self.assertEqual(alerts[0]["summary"], "Host CPU is high")

        with patch("ops.app.docker_client") as docker_client:
            docker_client.return_value.containers.list.return_value = []
            response = self.client.get("/api/ops/overview", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["alerts"][0]["status"], "resolved")

    def test_alertmanager_webhook_rejects_malformed_and_oversized_batches(self):
        for payload in (None, {"alerts": "invalid"}, {"alerts": [{}]}):
            with self.subTest(payload=payload):
                response = self.client.post("/internal/alerts", json=payload)
                self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/internal/alerts", json={"alerts": [{}] * 101}
        )
        self.assertEqual(response.status_code, 400)

    @patch("ops.app.recent_history", return_value=[])
    @patch("ops.app.docker_client")
    def test_overview_returns_runtime_and_service_data(self, docker_client, recent_history):
        docker_client.return_value.containers.list.return_value = []
        response = self.client.get("/api/ops/overview", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["runtime"], "docker")
        self.assertEqual(response.get_json()["services"], [])

    def test_pipeline_status_reports_unconfigured_integration_without_fake_runs(self):
        with patch.dict(
            os.environ,
            {"GITHUB_REPOSITORY": "", "GITHUB_ACTIONS_TOKEN": ""},
        ):
            response = self.client.get("/api/ops/pipeline", headers=self.headers)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["configured"])
        self.assertEqual(response.get_json()["runs"], [])

    def test_pipeline_status_returns_real_github_run_metadata(self):
        body = {
            "workflow_runs": [
                {
                    "id": 123,
                    "name": "CI/CD",
                    "display_title": "Fix image tags",
                    "head_branch": "main",
                    "head_sha": "a" * 40,
                    "status": "completed",
                    "conclusion": "success",
                    "created_at": "2026-12-06T10:00:00Z",
                }
            ]
        }
        response_context = Mock()
        response_context.__enter__ = Mock(return_value=response_context)
        response_context.__exit__ = Mock(return_value=False)
        response_context.read.return_value = json.dumps(body).encode()
        with patch.dict(
            os.environ,
            {
                "GITHUB_REPOSITORY": "Shreyansh200404/devp-pbl",
                "GITHUB_ACTIONS_TOKEN": "read-only-test-token",
            },
        ), patch("ops.app.urlopen", return_value=response_context) as github_request:
            ops_module.pipeline_cache.update({"expires_at": 0.0, "payload": None})
            response = self.client.get("/api/ops/pipeline", headers=self.headers)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["configured"])
        self.assertEqual(response.get_json()["runs"][0]["conclusion"], "success")
        self.assertEqual(
            response.get_json()["runs"][0]["url"],
            "https://github.com/Shreyansh200404/devp-pbl/actions/runs/123",
        )
        request = github_request.call_args.args[0]
        self.assertEqual(request.get_header("Authorization"), "Bearer read-only-test-token")

    def test_docker_client_uses_mounted_socket_and_negotiates_api_version(self):
        with patch.dict(
            os.environ,
            {"DOCKER_HOST": "unix:///var/run/docker.sock", "DOCKER_API_VERSION": "1.7"},
        ), patch("ops.app.docker.DockerClient") as docker_client:
            ops_module.docker_client()
        docker_client.assert_called_once_with(
            base_url="unix:///var/run/docker.sock", version="auto"
        )

    def test_docker_cli_environment_uses_configured_compose_project(self):
        with patch.object(ops_module, "PROJECT", "project12-validation"):
            environment = ops_module.docker_cli_environment()

        self.assertEqual(environment["COMPOSE_PROJECT_NAME"], "project12-validation")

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

    def test_scale_action_validates_replica_count(self):
        for replicas in (0, 9, 1.5, "2", True):
            with self.subTest(replicas=replicas):
                response = self.client.post(
                    "/api/ops/actions",
                    headers=self.headers,
                    json={"action": "scale", "service": "auth", "replicas": replicas},
                )
                self.assertEqual(response.status_code, 400)

    def test_scale_action_is_queued_with_requested_replica_count(self):
        with patch("ops.app.threading.Thread") as thread:
            response = self.client.post(
                "/api/ops/actions",
                headers=self.headers,
                json={"action": "scale", "service": "auth", "replicas": 3},
            )

        self.assertEqual(response.status_code, 202)
        self.assertEqual(thread.call_args.kwargs["args"][4], 3)

    def test_autoscale_action_is_restricted_to_kubernetes_hpa_services(self):
        for service in ("gateway", "payments", "notifications", "auth"):
            with self.subTest(service=service), patch("ops.app.RUNTIME", "docker"):
                response = self.client.post(
                    "/api/ops/actions",
                    headers=self.headers,
                    json={"action": "autoscale", "service": service},
                )
                self.assertEqual(response.status_code, 400)

    def test_kubernetes_scale_pins_hpa_and_waits_for_requested_replicas(self):
        apps = Mock()
        deployment = Mock()
        deployment.spec.replicas = 2
        apps.read_namespaced_deployment.return_value = deployment
        autoscaling = Mock()
        with patch(
            "ops.app.kube_clients",
            return_value=(Mock(), apps, autoscaling, Mock()),
        ), patch("ops.app.wait_for_kube_rollout") as wait:
            message = ops_module.kube_action("auth", "scale", None, 4)

        self.assertEqual(message, "Scaled auth to 4 replica(s)")
        autoscaling.patch_namespaced_horizontal_pod_autoscaler.assert_called_once_with(
            "auth",
            ops_module.KUBE_NAMESPACE,
            {"spec": {"minReplicas": 4, "maxReplicas": 4}},
        )
        apps.patch_namespaced_deployment.assert_called_once_with(
            "auth", ops_module.KUBE_NAMESPACE, {"spec": {"replicas": 4}}
        )
        wait.assert_called_once_with(apps, "auth", 4)

    def test_kubernetes_autoscale_restores_default_hpa_bounds(self):
        apps = Mock()
        autoscaling = Mock()
        with patch(
            "ops.app.kube_clients",
            return_value=(Mock(), apps, autoscaling, Mock()),
        ):
            message = ops_module.kube_action("orders", "autoscale", None)

        self.assertIn("2-8 replicas", message)
        autoscaling.patch_namespaced_horizontal_pod_autoscaler.assert_called_once_with(
            "orders",
            ops_module.KUBE_NAMESPACE,
            {"spec": {"minReplicas": 2, "maxReplicas": 8}},
        )

    def test_kubernetes_scale_recreates_hpa_after_service_was_stopped(self):
        apps = Mock()
        deployment = Mock()
        deployment.spec.replicas = 0
        apps.read_namespaced_deployment.return_value = deployment
        autoscaling = Mock()
        autoscaling.read_namespaced_horizontal_pod_autoscaler.side_effect = ApiException(
            status=404
        )
        with patch(
            "ops.app.kube_clients",
            return_value=(Mock(), apps, autoscaling, Mock()),
        ), patch("ops.app.wait_for_kube_rollout"):
            ops_module.kube_action("auth", "scale", None, 3)

        autoscaling.create_namespaced_horizontal_pod_autoscaler.assert_called_once()
        namespace, body = autoscaling.create_namespaced_horizontal_pod_autoscaler.call_args.args
        self.assertEqual(namespace, ops_module.KUBE_NAMESPACE)
        self.assertEqual(body["spec"]["minReplicas"], 3)
        self.assertEqual(body["spec"]["maxReplicas"], 3)

    def test_kubernetes_snapshot_keeps_stopped_deployment_manageable(self):
        core = Mock()
        core.list_namespaced_pod.return_value.items = []
        apps = Mock()
        deployment = Mock()
        deployment.metadata.name = "auth"
        deployment.metadata.labels = {"app": "auth"}
        deployment.spec.replicas = 0
        apps.list_namespaced_deployment.return_value.items = [deployment]
        metrics = Mock()
        metrics.list_namespaced_custom_object.side_effect = ApiException(status=404)
        with patch(
            "ops.app.kube_clients",
            return_value=(core, apps, Mock(), metrics),
        ):
            services = ops_module.kube_snapshot()

        self.assertEqual(
            [service for service in services if service["service"] == "auth"],
            [
                {
                    "id": "auth-deployment",
                    "name": "auth",
                    "service": "auth",
                    "image": "",
                    "status": "stopped",
                    "health": "stopped",
                    "cpu_percent": None,
                    "memory_used_mb": None,
                    "memory_limit_mb": None,
                    "memory_percent": None,
                }
            ],
        )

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

        for action in ("restart", "stop", "deploy", "rollback", "scale"):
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
                        3 if action == "scale" else None,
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
                elif action == "scale":
                    self.assertEqual(
                        compose_run.call_args.args[0],
                        ["docker", "compose", "up", "--scale", "auth=3", "-d", "auth"],
                    )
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
