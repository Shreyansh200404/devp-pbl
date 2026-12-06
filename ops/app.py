import hmac
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import docker
from flask import Flask, jsonify, request
from kubernetes import client as kube_client
from kubernetes import config as kube_config
from kubernetes.client.rest import ApiException

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
PROJECT = os.getenv("OPS_COMPOSE_PROJECT", "project12-advanced")
DATABASE = os.getenv("OPS_DATABASE", "/data/deployments.sqlite3")
TOKEN = os.getenv("OPS_API_TOKEN", "")
RUNTIME = os.getenv("OPS_RUNTIME", "docker")
KUBE_NAMESPACE = os.getenv("OPS_KUBE_NAMESPACE", "automated-platform")
VISIBLE_SERVICES = {
    "mysql", "redis", "rabbitmq", "auth", "products", "orders",
    "payments", "notifications", "gateway", "ops",
}
MANAGED_SERVICES = {"auth", "products", "orders", "payments", "notifications", "gateway"}
HPA_SERVICES = {"auth", "products", "orders"}
HPA_MIN_REPLICAS = 2
HPA_MAX_REPLICAS = 8
MAX_REPLICAS = 8
action_lock = threading.Lock()
pipeline_cache_lock = threading.Lock()
pipeline_cache = {"expires_at": 0.0, "payload": None}

if RUNTIME not in {"docker", "kubernetes"}:
    raise RuntimeError("OPS_RUNTIME must be 'docker' or 'kubernetes'")


def docker_host():
    return os.getenv("DOCKER_HOST") or "unix:///var/run/docker.sock"


def docker_client():
    return docker.DockerClient(base_url=docker_host(), version="auto")


def docker_cli_environment():
    environment = os.environ.copy()
    environment["DOCKER_HOST"] = docker_host()
    environment["COMPOSE_PROJECT_NAME"] = PROJECT
    environment.pop("DOCKER_CONTEXT", None)
    return environment


def valid_image_id(image_id):
    return isinstance(image_id, str) and re.fullmatch(
        r"sha256:[0-9a-f]{64}", image_id
    ) is not None


def connect_db():
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def database():
    connection = connect_db()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_db():
    database_dir = os.path.dirname(DATABASE)
    if database_dir:
        os.makedirs(database_dir, exist_ok=True)
    with database() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS deployments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                service TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL,
                before_image TEXT,
                rollback_target TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS alerts (
                fingerprint TEXT PRIMARY KEY,
                alertname TEXT NOT NULL,
                service TEXT NOT NULL,
                severity TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                ends_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )


def authorized():
    supplied = request.headers.get("Authorization", "")
    return bool(TOKEN) and hmac.compare_digest(supplied, f"Bearer {TOKEN}")


@app.before_request
def require_token():
    if request.path.startswith("/api/ops/") and not authorized():
        return jsonify(error="Valid operations bearer token required"), 401
    return None


@app.get("/health")
def health():
    return jsonify(service="ops", status="ok")


@app.post("/internal/alerts")
def receive_alerts():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
        return jsonify(error="An Alertmanager webhook payload is required"), 400
    alerts = payload["alerts"]
    if len(alerts) > 100:
        return jsonify(error="A maximum of 100 alerts may be submitted at once"), 400

    now = datetime.now(timezone.utc).isoformat()
    rows = []
    for alert in alerts:
        if not isinstance(alert, dict):
            return jsonify(error="Each alert must be an object"), 400
        labels = alert.get("labels")
        annotations = alert.get("annotations")
        if not isinstance(labels, dict) or not isinstance(annotations, dict):
            return jsonify(error="Alert labels and annotations must be objects"), 400
        fingerprint = alert.get("fingerprint")
        status = alert.get("status")
        if (
            not isinstance(fingerprint, str)
            or not fingerprint
            or len(fingerprint) > 128
            or not isinstance(status, str)
            or status not in {"firing", "resolved"}
        ):
            return jsonify(error="Alert fingerprint or status is invalid"), 400
        rows.append(
            (
                fingerprint,
                str(labels.get("alertname", "UnknownAlert"))[:150],
                str(labels.get("service", "platform"))[:100],
                str(labels.get("severity", "info"))[:30],
                status,
                str(annotations.get("summary", ""))[:1000],
                str(alert.get("startsAt", ""))[:64],
                str(alert.get("endsAt", ""))[:64],
                now,
            )
        )

    if rows:
        with database() as connection:
            connection.executemany(
                """INSERT INTO alerts
                   (fingerprint, alertname, service, severity, status, summary,
                    starts_at, ends_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(fingerprint) DO UPDATE SET
                     alertname=excluded.alertname,
                     service=excluded.service,
                     severity=excluded.severity,
                     status=excluded.status,
                     summary=excluded.summary,
                     starts_at=excluded.starts_at,
                     ends_at=excluded.ends_at,
                     updated_at=excluded.updated_at""",
                rows,
            )
    return jsonify(accepted=len(rows)), 202


def compose_containers(client, service):
    return client.containers.list(
        all=True,
        filters={
            "label": [
                f"com.docker.compose.project={PROJECT}",
                f"com.docker.compose.service={service}",
            ]
        },
    )


def kube_clients():
    kube_config.load_incluster_config()
    return (
        kube_client.CoreV1Api(),
        kube_client.AppsV1Api(),
        kube_client.AutoscalingV2Api(),
        kube_client.CustomObjectsApi(),
    )


def cpu_cores(quantity):
    value = str(quantity or "0")
    for suffix, multiplier in (("n", 1e-9), ("u", 1e-6), ("m", 1e-3)):
        if value.endswith(suffix):
            return float(value[:-1]) * multiplier
    return float(value)


def memory_bytes(quantity):
    value = str(quantity or "0")
    for suffix, multiplier in (
        ("Ki", 1024), ("Mi", 1024**2), ("Gi", 1024**3), ("Ti", 1024**4),
        ("k", 1000), ("M", 1000**2), ("G", 1000**3), ("T", 1000**4),
    ):
        if value.endswith(suffix):
            return float(value[:-len(suffix)]) * multiplier
    return float(value)


def kube_snapshot():
    core, apps, _, metrics_api = kube_clients()
    pods = core.list_namespaced_pod(
        KUBE_NAMESPACE,
        label_selector=f"app in ({','.join(sorted(VISIBLE_SERVICES))})",
    ).items
    deployments = apps.list_namespaced_deployment(
        KUBE_NAMESPACE,
        label_selector=f"app in ({','.join(sorted(VISIBLE_SERVICES))})",
    ).items
    metrics_by_pod = {}
    try:
        metrics = metrics_api.list_namespaced_custom_object(
            group="metrics.k8s.io",
            version="v1beta1",
            namespace=KUBE_NAMESPACE,
            plural="pods",
        )
        metrics_by_pod = {item["metadata"]["name"]: item for item in metrics["items"]}
    except ApiException as error:
        if error.status != 404:
            raise

    services = []
    for pod in pods:
        name = pod.metadata.name
        service = pod.metadata.labels.get("app", "unknown")
        phase = (pod.status.phase or "Unknown").lower()
        conditions = pod.status.conditions or []
        ready = any(condition.type == "Ready" and condition.status == "True" for condition in conditions)
        health = "healthy" if ready else "starting" if phase in {"pending", "running"} else phase
        usage = metrics_by_pod.get(name, {}).get("containers", [])
        cpu_used = sum(
            cpu_cores(container.get("usage", {}).get("cpu", "0")) for container in usage
        )
        memory_used = sum(
            memory_bytes(container.get("usage", {}).get("memory", "0"))
            for container in usage
        )
        cpu_requested = sum(
            cpu_cores(container.resources.requests.get("cpu", "0"))
            for container in pod.spec.containers
            if container.resources and container.resources.requests
        )
        memory_limit = sum(
            memory_bytes(container.resources.limits.get("memory", "0"))
            for container in pod.spec.containers
            if container.resources and container.resources.limits
        )
        pod_containers = pod.spec.containers
        if not isinstance(pod_containers, list):
            pod_containers = []
        services.append(
            {
                "id": (pod.metadata.uid or name)[:12],
                "name": name,
                "service": service,
                "image": ", ".join(
                    container.image
                    for container in pod_containers
                    if isinstance(container.image, str)
                    and container.image
                ),
                "status": "running" if phase == "running" else phase,
                "health": health,
                "cpu_percent": round(cpu_used / cpu_requested * 100, 2)
                if cpu_requested and usage else None,
                "memory_used_mb": round(memory_used / 1048576, 2) if usage else None,
                "memory_limit_mb": round(memory_limit / 1048576, 2) if memory_limit else None,
                "memory_percent": round(memory_used / memory_limit * 100, 2)
                if memory_limit and usage else None,
            }
        )
    services_with_pods = {service["service"] for service in services}
    for deployment in deployments:
        service = deployment.metadata.labels.get("app", deployment.metadata.name)
        if service in services_with_pods:
            continue
        replicas = deployment.spec.replicas or 0
        deployment_containers = deployment.spec.template.spec.containers
        if not isinstance(deployment_containers, list):
            deployment_containers = []
        services.append(
            {
                "id": f"{service}-deployment",
                "name": deployment.metadata.name,
                "service": service,
                "image": ", ".join(
                    container.image
                    for container in deployment_containers
                    if isinstance(container.image, str)
                    and container.image
                ),
                "status": "stopped" if replicas == 0 else "starting",
                "health": "stopped" if replicas == 0 else "starting",
                "cpu_percent": None,
                "memory_used_mb": None,
                "memory_limit_mb": None,
                "memory_percent": None,
            }
        )
    return services


def kube_logs(service):
    core, _, _, _ = kube_clients()
    pods = core.list_namespaced_pod(
        KUBE_NAMESPACE, label_selector=f"app={service}"
    ).items
    return [
        {
            "name": pod.metadata.name,
            "logs": core.read_namespaced_pod_log(
                pod.metadata.name, KUBE_NAMESPACE, tail_lines=200, timestamps=True
            ),
        }
        for pod in pods
    ]


def kube_deployment_template(service):
    _, apps, _, _ = kube_clients()
    deployment = apps.read_namespaced_deployment(service, KUBE_NAMESPACE)
    return kube_client.ApiClient().sanitize_for_serialization(deployment.spec.template)


def kube_rollback_template(service):
    _, apps, _, _ = kube_clients()
    revisions = apps.list_namespaced_replica_set(
        KUBE_NAMESPACE, label_selector=f"app={service}"
    ).items
    owned = [
        replica_set
        for replica_set in revisions
        if any(
            owner.kind == "Deployment" and owner.name == service
            for owner in (replica_set.metadata.owner_references or [])
        )
    ]
    current = max(
        (
            int(item.metadata.annotations.get("deployment.kubernetes.io/revision", "0"))
            for item in owned
        ),
        default=0,
    )
    previous = [
        item
        for item in owned
        if int(item.metadata.annotations.get("deployment.kubernetes.io/revision", "0")) < current
    ]
    if not previous:
        return None
    old = max(
        previous,
        key=lambda item: int(item.metadata.annotations.get("deployment.kubernetes.io/revision", "0")),
    )
    return kube_client.ApiClient().sanitize_for_serialization(old.spec.template)


def wait_for_kube_rollout(apps, service, replicas, timeout=300):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        deployment = apps.read_namespaced_deployment(service, KUBE_NAMESPACE)
        desired = deployment.spec.replicas if replicas is None else replicas
        status = deployment.status
        if (status.observed_generation or 0) >= (deployment.metadata.generation or 0):
            if desired == 0 and not (status.replicas or 0):
                return
            if (
                desired > 0
                and (status.updated_replicas or 0) >= desired
                and (status.available_replicas or 0) >= desired
            ):
                return
            conditions = status.conditions or []
            if any(
                condition.reason == "ProgressDeadlineExceeded"
                for condition in conditions
            ):
                raise RuntimeError(f"Kubernetes rollout failed for {service}")
        time.sleep(2)
    raise TimeoutError(f"Timed out waiting for Kubernetes rollout of {service}")


def set_kube_hpa(autoscaling, service, min_replicas, max_replicas):
    body = {
        "apiVersion": "autoscaling/v2",
        "kind": "HorizontalPodAutoscaler",
        "metadata": {"name": service, "namespace": KUBE_NAMESPACE},
        "spec": {
            "scaleTargetRef": {
                "apiVersion": "apps/v1",
                "kind": "Deployment",
                "name": service,
            },
            "minReplicas": min_replicas,
            "maxReplicas": max_replicas,
            "metrics": [
                {
                    "type": "Resource",
                    "resource": {
                        "name": "cpu",
                        "target": {
                            "type": "Utilization",
                            "averageUtilization": 70,
                        },
                    },
                }
            ],
        },
    }
    try:
        autoscaling.read_namespaced_horizontal_pod_autoscaler(service, KUBE_NAMESPACE)
    except ApiException as error:
        if error.status != 404:
            raise
        autoscaling.create_namespaced_horizontal_pod_autoscaler(
            KUBE_NAMESPACE, body
        )
    else:
        autoscaling.patch_namespaced_horizontal_pod_autoscaler(
            service,
            KUBE_NAMESPACE,
            {"spec": {"minReplicas": min_replicas, "maxReplicas": max_replicas}},
        )


def kube_action(service, action, rollback_target, scale_replicas=None):
    _, apps, autoscaling, _ = kube_clients()
    deployment = apps.read_namespaced_deployment(service, KUBE_NAMESPACE)
    now = datetime.now(timezone.utc).isoformat()
    if action == "stop":
        if service in {"auth", "products", "orders"}:
            try:
                autoscaling.delete_namespaced_horizontal_pod_autoscaler(
                    service, KUBE_NAMESPACE
                )
            except ApiException as error:
                if error.status != 404:
                    raise
        apps.patch_namespaced_deployment(
            service, KUBE_NAMESPACE, {"spec": {"replicas": 0}}
        )
        wait_for_kube_rollout(apps, service, 0)
        return "Scaled the deployment to zero; its HPA was paused if configured"

    if action == "autoscale":
        if service not in HPA_SERVICES:
            raise RuntimeError(f"Autoscaling is not configured for {service}")
        set_kube_hpa(
            autoscaling, service, HPA_MIN_REPLICAS, HPA_MAX_REPLICAS
        )
        return (
            f"Restored horizontal autoscaling for {service} "
            f"({HPA_MIN_REPLICAS}-{HPA_MAX_REPLICAS} replicas)"
        )

    if action == "scale":
        if type(scale_replicas) is not int or not 1 <= scale_replicas <= MAX_REPLICAS:
            raise RuntimeError(f"Replica count must be between 1 and {MAX_REPLICAS}")
        if service in HPA_SERVICES:
            set_kube_hpa(autoscaling, service, scale_replicas, scale_replicas)
        apps.patch_namespaced_deployment(
            service,
            KUBE_NAMESPACE,
            {"spec": {"replicas": scale_replicas}},
        )
        wait_for_kube_rollout(apps, service, scale_replicas)
        return f"Scaled {service} to {scale_replicas} replica(s)"

    template = (
        json.loads(rollback_target)
        if action == "rollback" and isinstance(rollback_target, str)
        else rollback_target if action == "rollback" else None
    )
    annotations = {"ops.automated-platform/action-at": now}
    if not template:
        template = kube_client.ApiClient().sanitize_for_serialization(
            deployment.spec.template
        )
    metadata = template.setdefault("metadata", {})
    pod_annotations = metadata.get("annotations") or {}
    pod_annotations.update(annotations)
    metadata["annotations"] = pod_annotations
    replicas = deployment.spec.replicas or 0
    apps.patch_namespaced_deployment(
        service,
        KUBE_NAMESPACE,
        {"spec": {"replicas": max(replicas, 1), "template": template}},
    )

    if service in HPA_SERVICES:
        set_kube_hpa(
            autoscaling, service, HPA_MIN_REPLICAS, HPA_MAX_REPLICAS
        )
    wait_for_kube_rollout(apps, service, None)
    if action == "rollback":
        return "Rolled back to the previous ReplicaSet's pod template"
    if action == "deploy":
        return "Triggered a rollout with the configured image; CI/CD publishes new images"
    return "Triggered a deployment restart"


def image_id_for(client, service):
    if RUNTIME == "kubernetes":
        return json.dumps(kube_deployment_template(service), separators=(",", ":"))
    snapshot = image_snapshot_for(client, service)
    image_id = snapshot.get("image_id") if snapshot else None
    return image_id if valid_image_id(image_id) else None


def image_snapshot_for(client, service):
    containers = compose_containers(client, service)
    if not containers:
        return None
    container = containers[0]
    container.reload()
    attrs = container.attrs
    config_image = (attrs.get("Config") or {}).get("Image")
    compose_image = (container.labels or {}).get("com.docker.compose.image")
    container_image = attrs.get("Image")
    snapshot = {
        "image_id": None,
        "config_image": config_image,
        "compose_image": compose_image,
        "container_image": container_image,
    }

    try:
        snapshot["image_id"] = container.image.id
    except docker.errors.ImageNotFound:
        app.logger.warning(
            "Container image ID %s is unavailable for %s; trying configured image %s",
            container_image,
            container.name,
            config_image,
        )
    except docker.errors.APIError as error:
        if getattr(error, "status_code", None) != 404:
            raise
        app.logger.warning(
            "Docker no longer has the image for %s; trying configured image %s",
            container.name,
            config_image,
        )

    if not valid_image_id(snapshot["image_id"]):
        references = (config_image, compose_image)
        if valid_image_id(container_image):
            references += (container_image,)
        for reference in references:
            if not reference:
                continue
            try:
                image = client.images.get(reference)
            except docker.errors.ImageNotFound:
                app.logger.warning(
                    "Docker image reference %s is unavailable for %s",
                    reference,
                    container.name,
                )
                continue
            except docker.errors.APIError as error:
                if getattr(error, "status_code", None) != 404:
                    raise
                app.logger.warning(
                    "Docker image reference %s is unavailable for %s",
                    reference,
                    container.name,
                )
                continue
            if valid_image_id(image.id):
                snapshot["image_id"] = image.id
                break

    return snapshot


def parse_image_snapshot(value):
    if not value:
        return {}
    try:
        snapshot = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return {"image_id": value} if isinstance(value, str) else {}
    if isinstance(snapshot, dict):
        return snapshot
    return {}


def tag_snapshot_image(client, rollback_target, destination_reference):
    snapshot = parse_image_snapshot(rollback_target)
    references = [
        snapshot.get("image_id"),
        snapshot.get("config_image"),
        snapshot.get("compose_image"),
        snapshot.get("container_image"),
    ]
    references = list(dict.fromkeys(reference for reference in references if reference))
    if not references:
        raise RuntimeError("Rollback snapshot has no usable Docker image reference")

    image = None
    missing_references = []
    for image_reference in references:
        if not valid_image_id(image_reference) and (
            "@" in image_reference or not image_reference.strip()
        ):
            continue
        try:
            image = client.images.get(image_reference)
            break
        except docker.errors.ImageNotFound:
            missing_references.append(image_reference)
        except docker.errors.APIError as error:
            if getattr(error, "status_code", None) != 404:
                raise
            missing_references.append(image_reference)
    if image is None:
        raise RuntimeError(
            "Rollback image is unavailable in Docker; checked "
            + ", ".join(missing_references or references)
        )

    if (
        not destination_reference
        or "@" in destination_reference
        or valid_image_id(destination_reference)
    ):
        raise RuntimeError(
            f"Cannot determine a tag destination from Compose image "
            f"{destination_reference!r}"
        )
    repository, separator, tag = destination_reference.rpartition(":")
    if not separator or "/" in tag:
        repository, tag = destination_reference, "latest"
    if not repository:
        raise RuntimeError(
            f"Cannot determine a repository from Compose image {destination_reference!r}"
        )
    if not image.tag(repository, tag=tag):
        raise RuntimeError(f"Could not tag rollback image as {repository}:{tag}")


def service_snapshot(client, service):
    containers = compose_containers(client, service)
    result = []
    for container in containers:
        container.reload()
        state = container.attrs.get("State", {})
        health = state.get("Health", {}).get("Status", state.get("Status", "unknown"))
        row = {
            "id": container.short_id,
            "name": container.name,
            "service": service,
            "image": (container.attrs.get("Config") or {}).get("Image", "unknown"),
            "status": state.get("Status", container.status),
            "health": health,
            "cpu_percent": None,
            "memory_used_mb": None,
            "memory_limit_mb": None,
            "memory_percent": None,
        }
        if state.get("Running"):
            stats = container.stats(stream=False)
            cpu = stats.get("cpu_stats", {})
            previous_cpu = stats.get("precpu_stats", {})
            cpu_delta = (
                cpu.get("cpu_usage", {}).get("total_usage", 0)
                - previous_cpu.get("cpu_usage", {}).get("total_usage", 0)
            )
            system_delta = cpu.get("system_cpu_usage", 0) - previous_cpu.get(
                "system_cpu_usage", 0
            )
            cores = cpu.get("online_cpus") or len(
                cpu.get("cpu_usage", {}).get("percpu_usage", []) or [1]
            )
            if cpu_delta > 0 and system_delta > 0:
                row["cpu_percent"] = round(cpu_delta / system_delta * cores * 100, 2)
            memory = stats.get("memory_stats", {})
            usage = memory.get("usage", 0)
            limit = memory.get("limit", 0)
            row["memory_used_mb"] = round(usage / 1048576, 2)
            row["memory_limit_mb"] = round(limit / 1048576, 2)
            if limit:
                row["memory_percent"] = round(usage / limit * 100, 2)
        result.append(row)
    return result


@app.get("/api/ops/overview")
def overview():
    try:
        if RUNTIME == "kubernetes":
            services = kube_snapshot()
        else:
            client = docker_client()
            services = [
                container
                for service in sorted(VISIBLE_SERVICES)
                for container in service_snapshot(client, service)
            ]
    except (docker.errors.DockerException, ApiException, kube_config.ConfigException) as error:
        return jsonify(error=f"Operations monitoring unavailable: {error}"), 503
    return jsonify(
        services=services,
        history=recent_history(),
        alerts=recent_alerts(),
        runtime=RUNTIME,
        generated_at=datetime.now(timezone.utc).isoformat(),
    )


@app.get("/api/ops/pipeline")
def pipeline_status():
    repository = os.getenv("GITHUB_REPOSITORY", "").strip()
    token = os.getenv("GITHUB_ACTIONS_TOKEN", "")
    if not repository or not token:
        return jsonify(
            configured=False,
            repository=repository or None,
            runs=[],
            message="Configure GITHUB_REPOSITORY and a read-only GITHUB_ACTIONS_TOKEN to show GitHub Actions runs.",
        )
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        return jsonify(error="GITHUB_REPOSITORY must use owner/repository format"), 500

    now = time.monotonic()
    with pipeline_cache_lock:
        if pipeline_cache["payload"] and pipeline_cache["expires_at"] > now:
            return jsonify(pipeline_cache["payload"])
        request = Request(
            f"https://api.github.com/repos/{repository}/actions/runs?per_page=10",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "User-Agent": "automated-microservices-platform",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with urlopen(request, timeout=5) as response:
                body = json.loads(response.read(1_000_001))
        except HTTPError as error:
            app.logger.warning("GitHub Actions status request failed with HTTP %s", error.code)
            return jsonify(error=f"GitHub Actions status request failed (HTTP {error.code})"), 503
        except (URLError, TimeoutError, OSError):
            app.logger.exception("GitHub Actions status request failed")
            return jsonify(error="GitHub Actions status is temporarily unavailable"), 503
        except (json.JSONDecodeError, UnicodeDecodeError):
            app.logger.exception("GitHub Actions returned an invalid response")
            return jsonify(error="GitHub Actions returned an invalid response"), 502

        workflow_runs = body.get("workflow_runs") if isinstance(body, dict) else None
        if not isinstance(workflow_runs, list):
            return jsonify(error="GitHub Actions returned an unexpected response"), 502
        runs = []
        for item in workflow_runs[:10]:
            if not isinstance(item, dict):
                continue
            run_id = item.get("id")
            runs.append(
                {
                    "id": run_id,
                    "name": str(item.get("name") or "Workflow")[:150],
                    "title": str(item.get("display_title") or "")[:200],
                    "branch": str(item.get("head_branch") or "")[:150],
                    "sha": str(item.get("head_sha") or "")[:40],
                    "status": str(item.get("status") or "unknown")[:30],
                    "conclusion": str(item.get("conclusion") or "")[:30],
                    "created_at": str(item.get("created_at") or "")[:64],
                    "url": (
                        f"https://github.com/{repository}/actions/runs/{run_id}"
                        if isinstance(run_id, int)
                        else None
                    ),
                }
            )
        payload = {
            "configured": True,
            "repository": repository,
            "runs": runs,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        pipeline_cache["expires_at"] = now + 60
        pipeline_cache["payload"] = payload
        return jsonify(payload)


def recent_history(limit=30):
    with database() as connection:
        rows = connection.execute(
            "SELECT id, service, action, status, message, created_at, updated_at "
            "FROM deployments ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


def recent_alerts(limit=50):
    with database() as connection:
        rows = connection.execute(
            """SELECT fingerprint, alertname, service, severity, status, summary,
                      starts_at, ends_at, updated_at
               FROM alerts ORDER BY updated_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/api/ops/logs")
def service_logs():
    service = request.args.get("service", "")
    if service not in VISIBLE_SERVICES:
        return jsonify(error="Unknown service"), 400
    try:
        if RUNTIME == "kubernetes":
            logs = kube_logs(service)
        else:
            client = docker_client()
            containers = compose_containers(client, service)
            logs = [
                {
                    "name": container.name,
                    "logs": container.logs(tail=200, timestamps=True).decode(
                        "utf-8", errors="replace"
                    ),
                }
                for container in containers
            ]
    except (docker.errors.DockerException, ApiException, kube_config.ConfigException) as error:
        return jsonify(error=f"Operations logs unavailable: {error}"), 503
    return jsonify(service=service, containers=logs)


def enqueue_action(service, action, rollback_target=None, scale_replicas=None):
    now = datetime.now(timezone.utc).isoformat()
    with database() as connection:
        if RUNTIME == "kubernetes":
            before_image = json.dumps(
                kube_deployment_template(service), separators=(",", ":")
            )
        elif action in {"deploy", "rollback"}:
            snapshot = image_snapshot_for(docker_client(), service)
            before_image = (
                json.dumps(snapshot, separators=(",", ":")) if snapshot else None
            )
        else:
            before_image = None
        cursor = connection.execute(
            """INSERT INTO deployments
               (service, action, status, message, before_image, rollback_target,
                created_at, updated_at)
               VALUES (?, ?, 'queued', 'Waiting to run', ?, ?, ?, ?)""",
            (service, action, before_image, rollback_target, now, now),
        )
        operation_id = cursor.lastrowid
    worker = threading.Thread(
        target=run_action,
        args=(operation_id, service, action, rollback_target, scale_replicas),
        daemon=True,
    )
    try:
        worker.start()
    except RuntimeError as error:
        update_operation(operation_id, "failed", f"Could not start action worker: {error}")
        raise
    return operation_id


def update_operation(operation_id, status, message):
    now = datetime.now(timezone.utc).isoformat()
    with database() as connection:
        connection.execute(
            "UPDATE deployments SET status=?, message=?, updated_at=? WHERE id=?",
            (status, message[-4000:], now, operation_id),
        )


def run_action(operation_id, service, action, rollback_target, scale_replicas=None):
    try:
        with action_lock:
            update_operation(operation_id, "running", "Action in progress")
            if RUNTIME == "kubernetes":
                message = kube_action(service, action, rollback_target, scale_replicas)
                update_operation(operation_id, "succeeded", message)
                return
            client = docker_client()
            containers = compose_containers(client, service)
            if action == "restart":
                if not containers:
                    raise RuntimeError("No matching container exists to restart")
                for container in containers:
                    container.restart(timeout=10)
                message = f"Restarted {len(containers)} container(s)"
            elif action == "stop":
                if not containers:
                    raise RuntimeError("No matching container exists to stop")
                for container in containers:
                    container.reload()
                    if container.status == "running":
                        container.stop(timeout=10)
                message = f"Stopped {len(containers)} container(s)"
            elif action == "deploy":
                result = subprocess.run(
                    ["docker", "compose", "up", "--build", "-d", service],
                    cwd="/workspace",
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=900,
                    env=docker_cli_environment(),
                )
                message = (result.stdout or "Deployment completed").strip()[-4000:]
            elif action == "scale":
                result = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "up",
                        "--scale",
                        f"{service}={scale_replicas}",
                        "-d",
                        service,
                    ],
                    cwd="/workspace",
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    env=docker_cli_environment(),
                )
                message = (
                    result.stdout or f"Scaled {service} to {scale_replicas} replica(s)"
                ).strip()[-4000:]
            elif action == "rollback":
                if not rollback_target:
                    raise RuntimeError("No previous successful deployment image is available")
                if not containers:
                    raise RuntimeError("No matching container exists to roll back")
                current_image = (containers[0].attrs.get("Config") or {}).get("Image")
                tag_snapshot_image(client, rollback_target, current_image)
                result = subprocess.run(
                    [
                        "docker", "compose", "up", "--no-build", "--force-recreate",
                        "-d", service,
                    ],
                    cwd="/workspace",
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=300,
                    env=docker_cli_environment(),
                )
                message = (result.stdout or "Rollback completed").strip()[-4000:]
            else:
                raise RuntimeError("Unsupported action")
        update_operation(operation_id, "succeeded", message)
    except Exception as error:
        message = (
            error.stderr or error.stdout or str(error)
            if isinstance(error, subprocess.CalledProcessError)
            else str(error)
        )
        app.logger.exception("Operation %s failed", operation_id)
        update_operation(operation_id, "failed", message)


@app.post("/api/ops/actions")
def create_action():
    data = request.get_json(silent=True) or {}
    service = data.get("service")
    action = data.get("action")
    if service not in MANAGED_SERVICES:
        return jsonify(error="Service is not available for management"), 400
    if action not in {"deploy", "restart", "stop", "rollback", "scale", "autoscale"}:
        return jsonify(error="Unsupported action"), 400
    scale_replicas = None
    if action == "scale":
        scale_replicas = data.get("replicas")
        if type(scale_replicas) is not int or not 1 <= scale_replicas <= MAX_REPLICAS:
            return jsonify(
                error=f"replicas must be a whole number from 1 to {MAX_REPLICAS}"
            ), 400
    if action == "autoscale" and (
        RUNTIME != "kubernetes" or service not in HPA_SERVICES
    ):
        return jsonify(error="Autoscaling is available only for Kubernetes HPA services"), 400
    rollback_target = None
    try:
        if action == "rollback":
            if RUNTIME == "kubernetes":
                rollback_target = kube_rollback_template(service)
            else:
                with database() as connection:
                    previous = connection.execute(
                        """SELECT before_image FROM deployments
                           WHERE service=? AND status='succeeded' AND action IN ('deploy', 'rollback')
                             AND before_image IS NOT NULL
                           ORDER BY id DESC LIMIT 1""",
                        (service,),
                    ).fetchone()
                rollback_target = previous["before_image"] if previous else None
            if not rollback_target:
                return jsonify(error="No previous successful deployment image is available"), 409
        operation_id = enqueue_action(
            service, action, rollback_target, scale_replicas
        )
    except (
        docker.errors.DockerException,
        ApiException,
        kube_config.ConfigException,
        RuntimeError,
    ) as error:
        return jsonify(error=f"Operations control unavailable: {error}"), 503
    with database() as connection:
        row = connection.execute(
            "SELECT id, service, action, status, message, created_at FROM deployments WHERE id=?",
            (operation_id,),
        ).fetchone()
    return jsonify(operation=dict(row)), 202


if __name__ == "__main__":
    if len(TOKEN) < 32:
        raise RuntimeError("OPS_API_TOKEN must contain at least 32 characters")
    initialize_db()
    app.run(host="0.0.0.0", port=8081)
