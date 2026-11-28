# Folio on the wisdom Kubernetes node

These manifests use namespace `default`, the existing `wisdom-pvc`, and the
existing PostgreSQL, Redis, and MinIO Docker services. They use production mode
with the browser origin `https://wisdom-dev.local` for the single node named
`wisdom`; applying them is a separate
step from preparing the files.

`DOCAGENT_PUBLIC_URL` is the browser origin, without `/folio`: the CSRF check
compares it directly with the HTTP Origin header. `DOCAGENT_BASE_PATH=/folio`
configures the application prefix separately. Build the frontend with the same
Docker build argument; changing the ConfigMap alone cannot rewrite bundled asset
URLs. Frontend assets, API requests, downloads, documentation and OAuth links then
use `/folio/`. The backend configures the server root path for a proxy that strips
that prefix. Register
`https://wisdom-dev.local/folio/api/auth/github/callback` with GitHub OAuth.
For local HTTP port forwarding instead, select development mode, clear
`DOCAGENT_BASE_PATH`, rebuild with an empty base-path argument, and set
`DOCAGENT_PUBLIC_URL` to `http://localhost:8001`.

The React frontend is included in `docagent:local`. The claim and namespace are
referenced, not created or replaced. The API, worker and scheduler each run one
replica with `Recreate` updates. All workloads are pinned to `wisdom`, allowing
them to use the same ReadWriteOnce claim on that node. ReadWriteOnce permits
multiple pods on one node; it does not mean one pod only. See the
[Kubernetes volume access-mode documentation](https://kubernetes.io/docs/concepts/storage/persistent-volumes/#access-modes).

## Networking and data

`hostNetwork: true` lets these pods reach your existing host-loopback PostgreSQL
and Redis ports. `dnsPolicy: ClusterFirstWithHostNet` preserves cluster DNS; see
the [Kubernetes DNS policy documentation](https://kubernetes.io/docs/concepts/services-networking/dns-pod-service/#pod-s-dns-policy).
The migration helper changes only the known Docker aliases `pgvector`, `redis`,
and `minio` to `127.0.0.1`, preserving credentials, ports, database number, and
other configured endpoints. Existing custom hostnames must resolve from the
host/cluster; Docker-only aliases need manually replacing with reachable URLs.

The API listens on the node's interfaces at port 8000. This is broader than the
Compose loopback-only binding: use the host firewall to restrict remote access.
Only one API replica can own that port. The ClusterIP Service is also provided.
For a future multi-node installation, move to reachable infrastructure endpoints
and ordinary pod networking before removing node pinning and scaling workloads.

Data remains in the existing PostgreSQL database and MinIO bucket/prefix. The
helper copies the existing encryption key, OAuth settings, AI keys, model choices
and reviewer configuration without printing them. It does not generate a new key.
ConfigMap values override imported deployment settings, including the browser
origin, Celery/real Redis, S3 storage, and disabled repository-test execution.

Only these directories are created on `wisdom-pvc`:

```text
folio/api/
folio/worker/
folio/scheduler/
```

A migration init container creates them and assigns UID/GID 10001 ownership. It
refuses symlinks and changes permissions only on these four directories, including
their parent `folio/`. It does not recursively chown the shared PVC or use fsGroup.
Application containers run as UID/GID 10001 with capabilities dropped. API and
worker temporary work is separate; scheduler state is persistent. Existing object
storage is reused, so copying the old Compose artifact volume is unnecessary for
this S3 profile. Keep that volume until historical downloads have been verified.

## Deploy from your root WSL terminal

Run these steps in order from the project root. Do not apply the whole directory
at once: the migration must finish before the workloads start. Back up the
database, encryption key and object storage before the cutover, and allow active
analyses to finish first.

```bash
cd /mnt/c/Users/nishi/Desktop/Folio
set -euo pipefail

# 1. Capture the current configuration BEFORE stopping the Compose API.
python3 deploy/kubernetes/prepare-secret.py

# 2. Build the frontend for /folio/ and import the image into containerd.
# Run as root, or prefix ctr with sudo. This is not Docker's containerd socket.
python3 scripts/build-image.py --base-path /folio --tag docagent:local
docker save docagent:local | ctr --address /run/containerd/containerd.sock --namespace k8s.io images import -

# 3. Stop only the Folio Compose processes; keep infrastructure and volumes.
# Give the worker time to finish active work.
docker compose stop -t 300 api worker scheduler

# 4. Apply configuration, prepare the PVC directories and migrate the database.
kubectl -n default apply -f deploy/kubernetes/configmap.yaml
kubectl -n default apply -f .data/kubernetes/folio-secret.yaml
kubectl -n default apply -f deploy/kubernetes/migrate.yaml
kubectl -n default wait --for=condition=complete job/folio-migrate --timeout=600s

# 5. Start the application only after the migration completes successfully.
kubectl -n default apply -f deploy/kubernetes/workloads.yaml
kubectl -n default rollout status deployment/folio-worker --timeout=300s
kubectl -n default rollout status deployment/folio-scheduler --timeout=300s
kubectl -n default rollout status deployment/folio-api --timeout=300s

# 6. Verify infrastructure through the Kubernetes application container.
kubectl -n default exec deployment/folio-api -- docagent check-services
kubectl -n default get pods -l app.kubernetes.io/part-of=folio -o wide

# 7. Verify the existing HTTPS proxy can reach the API.
curl --fail https://wisdom-dev.local/folio/api/health
```

The helper requires only Python 3 and the Docker CLI inside WSL. The resulting
Secret file is under the already Git-ignored `.data/` directory. It refuses to
overwrite an existing file; for a new export use `--output` with a new private
filename and apply that file instead. Alternatively, fill in `secret.yaml.example`
and save the completed manifest under `.data/kubernetes/`.

All images use `imagePullPolicy: Never`. If Kubernetes reports
`ErrImageNeverPull`, verify the import used the kubelet's containerd socket and
namespace `k8s.io`. If that socket is customized on your node, use the configured
kubelet runtime endpoint. No registry login or image push is needed for this
single-node import workflow.

Readiness checks query `/api/health`, including PostgreSQL access. API liveness
checks only the TCP listener so a temporary database outage does not cause a
restart loop. Worker/scheduler rollout status confirms their processes started;
verify the worker responds and completes a real job as described below.

## Verify and troubleshoot

In another WSL terminal:

```bash
kubectl -n default logs deployment/folio-api --tail=100
kubectl -n default logs deployment/folio-worker --tail=100
kubectl -n default logs deployment/folio-scheduler --tail=100
kubectl -n default logs job/folio-migrate --all-containers=true

# Runs a real demo and writes/removes its own temporary service probes.
kubectl -n default exec deployment/folio-api -- docagent check-services --write-probe --api-url http://localhost:8000 --output /data/live-checks/kubernetes.json
```

The internal check URL is localhost:8000 because the API itself owns that host
port. The authenticated live check shown above requires the development HTTP
profile. For production, use an HTTPS API URL that your proxy routes to Folio
so secure session cookies work. The browser origin must match
`DOCAGENT_PUBLIC_URL` for browser mutations and OAuth.

Model IDs are set in `configmap.yaml`; their current values were copied from
`.env`, not checked against provider account access. Put the corresponding
`DOCAGENT_OPENAI_API_KEY`, `DOCAGENT_ANTHROPIC_API_KEY` and/or
`DOCAGENT_GEMINI_API_KEY` in the Secret. Leave unused providers empty. Kubernetes
does not import the repository `.env` automatically; copy existing credentials
into a private copy of `secret.yaml.example`, or use the migration helper to
preserve the running Compose container's values. Preserve the existing encryption
key. Restart the API, worker and scheduler after changing their environment.

## Updating the image or configuration

For an existing deployment, this base-path change needs a rebuilt image as well
as the ConfigMap. It does not change the database schema. From the updated project
root on `wisdom`, run:

```bash
bash <<'SH'
set -euo pipefail
python3 scripts/build-image.py --base-path /folio --tag docagent:local
docker save docagent:local | ctr --address /run/containerd/containerd.sock --namespace k8s.io images import -
kubectl -n default apply -f deploy/kubernetes/configmap.yaml
kubectl -n default rollout restart deployment/folio-api deployment/folio-worker deployment/folio-scheduler
kubectl -n default rollout status deployment/folio-api --timeout=300s
SH
```

The build helper creates an explicit source archive and passes it to Docker via
stdin. This avoids the WSL `/mnt/c` error `failed to xattr .pytest_cache: permission
denied`, even when the cache is already in `.dockerignore`. It does not traverse
root caches, virtual environments, `.env` or private deployment Secrets. It includes
current source files, including uncommitted changes. After building, it runs the
image without network access to check the JavaScript, CSS and favicon base paths.
The shell block stops on a failed build, verification or import before restarting
Kubernetes workloads.

Keep the existing proxy `rewrite ^/folio/(.*)$ /$1 break;` before
`proxy_pass http://host.docker.internal:8000;`. No root `/assets` or `/api` proxy
locations are needed. Verify the refreshed `/folio/` HTML requests
`/folio/assets/...` and `/folio/favicon.svg`, with CSS and JavaScript MIME types
on the asset responses. Keep the previously synchronized Secret unchanged.

Use a versioned image tag for repeatable upgrades. Import it into containerd and
update every image reference in both manifest files, including the migration init
container. If reusing `docagent:local`, reimport the rebuilt image before restarting
pods; Kubernetes will not automatically detect a changed local tag.

Before migrations, stop the Kubernetes applications. Updating a Secret/ConfigMap
alone does not reload environment variables in running containers.

```bash
kubectl -n default scale deployment/folio-api deployment/folio-worker deployment/folio-scheduler --replicas=0
kubectl -n default wait --for=delete pod -l app.kubernetes.io/part-of=folio,app.kubernetes.io/component=api --timeout=120s
kubectl -n default wait --for=delete pod -l app.kubernetes.io/part-of=folio,app.kubernetes.io/component=worker --timeout=360s
kubectl -n default wait --for=delete pod -l app.kubernetes.io/part-of=folio,app.kubernetes.io/component=scheduler --timeout=120s

# Apply any updated configuration/Secret before creating the new migration Job.
kubectl -n default delete job folio-migrate --ignore-not-found
kubectl -n default apply -f deploy/kubernetes/migrate.yaml
kubectl -n default wait --for=condition=complete job/folio-migrate --timeout=600s
kubectl -n default apply -f deploy/kubernetes/workloads.yaml
```

For an HTTPS deployment, configure a TLS ingress/gateway or your existing reverse
proxy, update `DOCAGENT_PUBLIC_URL` and allowed hosts, select production mode, and
update the OAuth callback. Keep PostgreSQL, Celery and the existing encryption key.
