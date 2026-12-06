# Automated Microservices Deployment Platform

An educational, locally runnable DevOps platform built around the existing Flask store. It includes independent Flask services, MySQL, Redis, RabbitMQ, an Nginx frontend/API gateway, an authenticated operations API, deployment history, and Docker/Kubernetes/Ansible/GitHub Actions workflows.

## Architecture

- **Frontend and gateway:** Nginx serves the multi-page storefront at `/`, buyer account pages, admin pages under `/admin*.html`, and the DevOps operations dashboard at `/ops.html`; `/store.html` opens the product collection.
- **Services:** Flask auth, products, orders, and simulated payments APIs, plus an asynchronous RabbitMQ notification worker. Python images use multi-stage builds; application service processes run as a non-root user.
- **Data and messaging:** MySQL stores auth, products, orders, and payment history in their service-owned databases; Redis caches the active catalog; RabbitMQ carries registration, order, payment, product, and inventory events to the notifications worker.
- **Customer wishlist:** The Products service owns a persistent, per-user wishlist table and exposes authenticated list/add/remove endpoints through the existing API gateway. Wishlist entries reference active products and remain isolated by the authenticated account.
- **Operations API:** Monitors Compose containers or Kubernetes pods, reports resource snapshots and logs, authenticates dashboard operations with a bearer token, and records deploy/restart/stop/rollback history plus Alertmanager incidents in SQLite.
- **Observability:** The optional Compose observability override scrapes service request/latency metrics and health probes, provisions Grafana dashboards, stores Docker JSON logs in Loki, and sends Prometheus alerts to the operations incident history.
- **Infrastructure:** Docker Compose for local use, Kubernetes Deployments/Services/Ingress/Secrets/ConfigMaps/HPAs, an Ansible host-setup playbook, and a GitHub Actions build/deployment workflow.

The project intentionally retains MySQL, Redis, RabbitMQ, and the existing service architecture. The payment endpoint is a simulation and does not handle real payment data.

## Run locally with Docker Compose

### 1. Prerequisites

- Docker Engine and Docker Compose v2 (`docker compose version`)
- Python 3 for generating random secret values

### 2. Configure secrets

Do not overwrite an existing `.env`. If you do not have one yet, create it from the example:

```bash
cp .env.example .env
```

On Linux, set the Docker socket's group ID in the shell before starting Compose so the non-root operations container can access the host Docker API:

```bash
export DOCKER_GID="$(stat -c '%g' /var/run/docker.sock)"
```

Add or update the following keys in `.env`. For a **new database volume**, set `DB_PASSWORD` and `MYSQL_ROOT_PASSWORD` to the same random value. For an existing MySQL volume created by the original project, keep `DB_PASSWORD=rootpass` (the original configured password) until you intentionally rotate the stored MySQL root credential; changing `MYSQL_ROOT_PASSWORD` alone does not change an initialized volume. Use a new random value for each other password/token; the RabbitMQ password should be hexadecimal so it is safe in the AMQP URL.

```dotenv
DB_PASSWORD=<random database password>
MYSQL_ROOT_PASSWORD=<same value as DB_PASSWORD for a new database volume>
JWT_SECRET=<random JWT signing secret, at least 32 characters>
OPS_API_TOKEN=<random operations token, at least 32 characters>
RABBITMQ_USER=platform
RABBITMQ_PASSWORD=<random hexadecimal password>
DASHBOARD_BIND_ADDRESS=127.0.0.1
GRAFANA_ADMIN_PASSWORD=<unique strong Grafana password for observability>
GITHUB_REPOSITORY=Shreyansh200404/devp-pbl
GITHUB_ACTIONS_TOKEN=<optional token with Actions read access>
```

Generate random hexadecimal values with `python3 -c 'import secrets; print(secrets.token_hex(32))'`. Compose preserves the original `rootpass` database default for existing volumes, and `guest` RabbitMQ credentials for backward-compatible local startup; replace these for new installs and keep `.env` private (`chmod 600 .env`). Never commit it.

### 3. Start the project

```bash
docker compose config --quiet
docker compose up --build -d
docker compose ps
```

Open [http://localhost:8080](http://localhost:8080) for the storefront. Open [http://localhost:8080/ops.html](http://localhost:8080/ops.html) to use the DevOps dashboard; enter the `OPS_API_TOKEN` value from `.env` to connect. The operations dashboard refreshes container/pod health and resource snapshots every five seconds. The Docker operations API is scoped to the project's six application services; database and broker containers are monitor-only.

The gateway and RabbitMQ management UI bind to localhost by default. Keep them private; do not expose the Docker socket or operations API to untrusted networks. The operations container can control the local Docker daemon, so treat its token and host as privileged.

### Optional observability stack

The base Compose deployment remains independent of monitoring. To start Prometheus, Alertmanager, Grafana, Loki, Promtail, the blackbox exporter, and the host exporter, first add a unique `GRAFANA_ADMIN_PASSWORD` to `.env`, then run:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.observability.yml up --build -d
```

Open Grafana at [http://localhost:3000](http://localhost:3000) (`admin` plus your configured Grafana password). Prometheus and Alertmanager are available on localhost ports 9090 and 9093. The provisioned **Microservices Platform** dashboard graphs real request rate, 5xx ratio, p95 latency, and host CPU/memory. Service `/metrics` endpoints are private to the Compose network. Promtail reads Docker JSON log files through a read-only host mount; it does not mount the Docker socket. Alertmanager forwards fired/resolved alerts to the private Ops service, where authenticated dashboard users can inspect incident history. Set `GITHUB_REPOSITORY` and a fine-grained `GITHUB_ACTIONS_TOKEN` with **Actions: read** to show real workflow runs in the operations dashboard; without them the dashboard explicitly reports that the integration is unconfigured. The `node-exporter` host metrics are most complete on Linux; Docker Desktop reports its Linux VM rather than the underlying desktop OS.

Stop the optional monitoring services without stopping the store:

```bash
docker compose -f docker-compose.yml -f docker-compose.observability.yml stop prometheus alertmanager grafana loki promtail blackbox-exporter node-exporter
```

Monitoring data uses named volumes. Do not use `docker compose down -v` unless you intend to delete monitoring and application data.

### 4. Use the storefront

Register at `/register.html` and log in at `/login.html`. Browse and search the live product catalog at `/products.html`, add available products to the cart, and check out. Your account dashboard, profile, order history, and order detail pages are available after login. The `/store.html` URL remains as a compatibility redirect to the catalog.

Public registration always creates a customer account. To enable the admin dashboard and product management for a demo user, promote the account directly in the database:

```bash
docker compose exec mysql mysql -uroot -p auth_db
```

Enter the `DB_PASSWORD` when prompted, then run:

```sql
UPDATE users SET role='admin' WHERE email='YOUR_EMAIL';
```

Log in again to receive an admin token and open `/admin.html`. Dedicated views are available at `/admin-products.html`, `/admin-orders.html`, `/admin-users.html`, `/admin-analytics.html`, and `/admin-settings.html`. Product management, order status changes, user listing, and role changes are enforced by the owning service; changing browser storage or role display does not grant access. Public registration always assigns the customer role. Newly promoted users must sign in again to receive an updated JWT.

Orders calculates totals from the live catalog and reserves stock through an authenticated Orders-to-Products service call. Cancellation restores only stock reserved for orders created after this upgrade, with idempotent adjustment references so retries do not double-restore inventory. Existing orders receive additive defaults and are not incorrectly treated as reservations. Product removal is a soft archive, preserving order snapshots. Orders can progress from pending to processing, shipped, and delivered; cancellation of a successfully paid order is blocked because no refund processor exists.

Checkout offers the existing simulation-only payment service. Payment attempts and their transaction IDs are saved in the Orders database. A successful simulated payment is included in revenue; failed attempts remain visible in payment history. No real card data or payment credentials are collected.

The notification worker consumes both the existing `order_events` queue and the new `order_events_v2` queue. The versioned queue uses a dead-letter queue without changing the declaration of a queue that may already exist in RabbitMQ. Event IDs are recorded in a persistent SQLite database to prevent processing duplicate deliveries. Compose uses a named `notifications_data` volume; Kubernetes uses the `notifications-data` PVC. Notifications are emitted to service logs; there is no email/SMS delivery integration.

The Auth, Products, and Orders services apply additive MySQL migrations at startup for account creation dates, product categories/status, idempotent inventory adjustments, order payment/reservation fields, and payment attempts. Existing records are preserved. Review backups and monitor the migration logs on first startup. Product images, account activation, refunds, and persistent admin preferences are not supported by the current service/data model; admin view preferences are browser-local.

Order-created, order-status, payment, registration, product, and inventory events continue through RabbitMQ to the notification worker:

```bash
docker compose logs -f notifications
```

The RabbitMQ management UI is [http://localhost:15672](http://localhost:15672); use the `RABBITMQ_USER` and `RABBITMQ_PASSWORD` values from `.env`.

### Store API routes

The browser uses only the existing gateway prefixes:

- `POST /api/auth/register` and `POST /api/auth/login`
- Admin-only `GET /api/auth/users`, `PATCH /api/auth/users/<id>/role`
- `GET /api/products/`; admin-only `POST /api/products/`, `PUT /api/products/<id>`, `DELETE /api/products/<id>` (soft archive)
- Authenticated `GET /api/products/wishlist`, `POST /api/products/wishlist` with `{"product_id": 42}`, and `DELETE /api/products/wishlist/<product_id>`
- Authenticated `GET /api/orders/` and `POST /api/orders/`; `GET /api/orders/<id>` returns an order only to its owner or an admin
- `POST /api/orders/<id>/pay` (owner/admin; simulation only), `PATCH /api/orders/<id>/status` (owner cancellation or admin state transition), and admin-only `GET /api/orders/admin/analytics`
- Orders-only signed service calls to Payments `/simulate` and Products `/internal/inventory/adjust`; these are not usable by customer JWTs

New orders save product names and server-calculated unit/line prices as an order-time snapshot. Older orders without that snapshot are displayed using available catalog information.

### 5. Operate and monitor services

Use the dashboard controls to deploy (build and recreate), restart, stop, scale, or roll back an application service. Scaling is limited to 1-8 replicas and is recorded in deployment history. Compose applies the selected replica count with `docker compose up --scale`; in Kubernetes, scaling an HPA-managed service temporarily pins its minimum and maximum to the selected count. Use **Autoscale** to restore the configured HPA range (2-8 replicas). Only one action set is shown for each service, even when it has multiple containers or pods. Actions run asynchronously and their result appears in deployment history. Rollback becomes available after a successful deployment with a previous image/ReplicaSet to restore.

The operations API uses `Authorization: Bearer <OPS_API_TOKEN>`. `POST /api/ops/actions` accepts `{"action":"scale","service":"auth","replicas":3}` for an integer replica count from 1 to 8. `{"action":"autoscale","service":"auth"}` restores the Kubernetes HPA range; it is rejected for Compose and for services without an HPA.

Useful commands:

```bash
docker compose ps
docker compose logs -f auth products orders notifications ops
docker compose exec redis redis-cli PING
docker compose exec rabbitmq rabbitmq-diagnostics ping
docker compose down
```

`docker compose down` retains MySQL, Redis, notification idempotency, and operations history volumes. `docker compose down -v` permanently deletes this local demo data.

## Kubernetes deployment

The Kubernetes manifests deploy the same application, MySQL, Redis, RabbitMQ, and a namespace-scoped operations API. Local manifests use the `:local` image tags shown below; CI replaces those references with lowercase GHCR images tagged with the commit SHA. The dashboard reports actual image refs, pod readiness/logs/resources, and deployment actions/history. CPU and memory figures require Metrics Server; HPA also requires the cluster metrics API.

For a local Minikube cluster:

```bash
minikube start
minikube addons enable metrics-server
minikube addons enable ingress

docker build -t automated-platform-service:local -f services/Dockerfile services
docker build -t automated-platform-gateway:local -f api-gateway/Dockerfile .
docker build -t automated-platform-ops:local -f ops/Dockerfile .
minikube image load automated-platform-service:local
minikube image load automated-platform-gateway:local
minikube image load automated-platform-ops:local

kubectl apply -f k8s/namespace.yaml
```

Create the Kubernetes Secret using fresh random credentials. Keep secret values out of shell history and use a secrets manager for shared/production clusters. For a local-only cluster, the following reads the already-private `.env` values:

```bash
set -a
. ./.env
set +a
kubectl create secret generic automated-platform-secrets \
  --namespace automated-platform \
  --from-literal=MYSQL_ROOT_PASSWORD="$DB_PASSWORD" \
  --from-literal=DB_PASSWORD="$DB_PASSWORD" \
  --from-literal=JWT_SECRET="$JWT_SECRET" \
  --from-literal=RABBITMQ_USER="$RABBITMQ_USER" \
  --from-literal=RABBITMQ_PASSWORD="$RABBITMQ_PASSWORD" \
  --from-literal=OPS_API_TOKEN="$OPS_API_TOKEN"

kubectl apply -k k8s/
kubectl get pods,services,hpa -n automated-platform
kubectl port-forward service/gateway 8080:80 -n automated-platform
```

Open [http://localhost:8080](http://localhost:8080) and connect with the same operations token. Alternatively configure the `platform.local` Ingress hostname to resolve to your ingress controller. `kubectl top pods -n automated-platform` verifies metrics availability.

The Kubernetes operations ServiceAccount is limited to this namespace. Stop removes an app's HPA before scaling its Deployment to zero; deploy/restart restores the standard HPA for auth, products, and orders. Kubernetes dashboard deploy actions roll out the currently configured image; publish new code with CI/CD.

## Ansible host setup

On a Debian/Ubuntu host with network access, the playbook installs Docker Engine and the Compose v2 plugin, enables Docker, validates `.env`, and builds/starts the project. It uses privilege escalation to configure the host:

```bash
ansible-playbook -i ansible/inventory.ini ansible/site.yml --ask-become-pass
```

## GitHub Actions CI/CD

`.github/workflows/ci.yml` lints and tests the Python services, audits Python dependencies, validates Dockerfiles, Compose and Kustomize, runs API health checks against a real Compose stack, then builds and scans the shared service, gateway, and operations images. Trivy reports high and critical findings and blocks critical findings. GHCR owner/repository paths are lowercased dynamically. Commit-SHA tags are pushed on non-PR runs, and `latest` is pushed only from `main`.

Kubernetes deployment is disabled unless explicitly enabled. To configure staging, set repository/environment variable `ENABLE_STAGING_DEPLOY=true`; to configure production, set `ENABLE_PRODUCTION_DEPLOY=true` and configure required reviewers for the GitHub `production` environment. Production runs only after a successful staging deployment when staging is enabled, and the environment approval gate must be satisfied. Configure `RABBITMQ_USER` as an Actions variable and these Actions secrets in each enabled environment:

- `KUBECONFIG_B64`: base64-encoded kubeconfig for that target cluster
- `MYSQL_ROOT_PASSWORD`, `JWT_SECRET`, `RABBITMQ_PASSWORD`, and `OPS_API_TOKEN`
- `GHCR_PULL_TOKEN`: a narrowly scoped token with read access to the published GHCR packages

When enabled, pushes to `main` apply manifests, refresh Kubernetes Secrets, deploy SHA-pinned images, wait for every deployment rollout, and check gateway health. A failed rollout triggers an attempt to restore the previous application Deployment revisions. No cluster is contacted unless its deployment variable is enabled and its kubeconfig secret is present. Use separate kubeconfigs and secrets for staging and production.

The `.env.example` contains placeholders only. Any credentials previously committed in an example file should be rotated, and removing them from the current file does not erase them from Git history.

## Tests

```bash
python3 -m pip install -r services/requirements.txt -r ops/requirements.txt
python3 -m compileall -q services ops
python3 -m unittest discover -s ops/tests -v
python3 -m unittest discover -s services/tests -v
docker compose config --quiet
kubectl kustomize k8s/ >/tmp/platform-k8s.yaml
```

This is a demonstration project, not a production-ready control plane. Before production use, replace local secrets with managed secret storage, add TLS and rate limits, apply hardened network policies, back up persistent data, and review the privileged local Docker-socket deployment model.
