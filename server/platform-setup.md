# Learning Platform — Setup & Deployment Guide

This guide covers building and deploying the Learning Platform on the Kubernetes cluster established in `../setup.md`. All components run inside the cluster — there is no local development server workflow.

## Prerequisites

- Kubernetes cluster running with Ingress and MetalLB (see `../setup.md`)
- `vscode-manager` deployed (see `../vscode-setup.md`)
- `buildah` available on k8s-server
- `uv` (Python), `bun` (frontend tooling) installed on k8s-server

```bash
# Install if not already present
curl -LsSf https://astral.sh/uv/install.sh | sh
sudo dnf install -y nodejs npm
npm install -g bun
```

---

## 1. TLS Certificate

Generate a certificate for `platform.k8s.local` and create the K8s secret:

```bash
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout platform.key -out platform.crt \
  -subj "/CN=platform.k8s.local/O=Learning Platform" \
  -addext "subjectAltName=DNS:platform.k8s.local,IP:10.10.10.50"

kubectl create secret tls platform-tls --key=platform.key --cert=platform.crt
```

Trust the certificate on **k8s-server**:

```bash
sudo cp platform.crt /etc/pki/ca-trust/source/anchors/platform.crt
sudo update-ca-trust
echo "10.10.10.50 platform.k8s.local" | sudo tee -a /etc/hosts
```

Repeat on **k8s-client**: copy the cert over, run the same trust and hosts commands.

---

## 2. Create Secrets

```bash
kubectl create secret generic platform-secrets \
  --from-literal=POSTGRES_PASSWORD='strong-password-here' \
  --from-literal=SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  --from-literal=FIRST_SUPERUSER='admin@example.com' \
  --from-literal=FIRST_SUPERUSER_PASSWORD='strong-password-here' \
  --dry-run=client -o yaml | kubectl apply -f -
```

---

## 3. Build and Push Images

All builds happen from the project root since the Dockerfiles expect that context.

```bash
cd ~/Project/learning-platform

# Backend
buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest

# Frontend
buildah bud -f frontend/Dockerfile --build-arg VITE_API_URL=https://platform.k8s.local \
  -t platform-frontend:latest .
buildah push platform-frontend:latest docker://registry.k8s.local/platform-frontend:latest
```

---

## 4. Deploy

```bash
kubectl apply -f k8s-manifests/platform.yaml
```

This creates PostgreSQL, the backend (with an init container that runs migrations and seeds the admin user), the frontend, and the Ingress routing for `platform.k8s.local`.

Wait for everything to come up:

```bash
kubectl get pods -l app=learning-platform -w
```

Expected steady state:

```
platform-backend-...    1/1     Running
platform-db-...         1/1     Running
platform-frontend-...   1/1     Running
```

The platform is accessible at **https://platform.k8s.local**.

---

## 5. Deploying Updates

### Backend changes

```bash
cd ~/Project/learning-platform
buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest
kubectl rollout restart deployment/platform-backend
```

The init container automatically runs `alembic upgrade head` and seeds data on every restart, so new migrations are applied automatically.

### Frontend changes

If routes or models changed, regenerate the client first:

```bash
cd ~/Project/learning-platform/backend
uv sync
cd ~/Project/learning-platform
bash scripts/generate-client.sh
```

Then rebuild and redeploy:

```bash
buildah bud -f frontend/Dockerfile --build-arg VITE_API_URL=https://platform.k8s.local \
  -t platform-frontend:latest .
buildah push platform-frontend:latest docker://registry.k8s.local/platform-frontend:latest
kubectl rollout restart deployment/platform-frontend
```

### Database migrations

After changing SQLModel models in `backend/app/models.py`:

```bash
cd ~/Project/learning-platform/backend
uv sync
source ../.venv/bin/activate

# Port-forward the database temporarily
kubectl port-forward svc/platform-db 5432:5432 &

# Generate migration (uses POSTGRES_SERVER=localhost from .env)
POSTGRES_SERVER=localhost alembic revision --autogenerate -m "Description of change"

# Stop the port-forward
kill %1
```

The migration file is committed to git. It will be applied automatically on the next backend deployment via the init container.

---

## 6. Troubleshooting

### Check pod logs

```bash
kubectl logs deployment/platform-backend
kubectl logs deployment/platform-frontend
kubectl logs deployment/platform-db
```

### Check init container (migration) logs

```bash
# Find the backend pod name
kubectl get pods -l component=backend

# View init container logs
kubectl logs <pod-name> -c migrate
```

### Image build fails on a build-time dependency (corrupted uv cache)

The backend Dockerfile uses a persistent `buildah` cache mount for uv
(`--mount=type=cache,target=/root/.cache/uv`). If that cache becomes
corrupted, the editable build of the `app` package (STEP 12,
`uv sync --frozen --package app`) fails with a build-isolation error where a
dependency is present but **missing part of itself**, e.g.:

```
ModuleNotFoundError: No module named 'packaging.version'
# or
AttributeError: module 'tomli' has no attribute 'loads'
```

These are not bad releases — the cached wheels are damaged. Clear the cache
and rebuild without the layer cache:

```bash
buildah prune -a -f
buildah bud --no-cache -f backend/Dockerfile -t platform-backend:latest .
```

> **Important:** a failed `buildah bud` leaves the previously built image
> still tagged `platform-backend:latest`. If you then run `buildah push`
> and `kubectl rollout restart`, you will silently redeploy the **old**
> image. Always confirm the build reached `COMMIT` / `Successfully tagged`
> before pushing, and verify the migration actually ran (see below).

### Verify a migration was applied

A successful backend rollout should show the new revision being applied:

```bash
kubectl logs deploy/platform-backend -c migrate | grep -i upgrade
# e.g.: Running upgrade c4d5e6f7a8b9 -> d5e6f7a8b9c0
```

If `grep` prints nothing, `alembic upgrade head` found the DB already at
head — which usually means the pod came up on a **stale image** (the build
or push didn't actually update `platform-backend:latest`). Rebuild/push and
roll again.

### `generate-client.sh` fails with `openapi-ts: command not found`

The client generator runs from the frontend workspace's `node_modules`,
which may not be installed on the build host. Install workspace deps first:

```bash
bun install                          # from the repo root; uses bun.lock
bash scripts/generate-client.sh
```

Regenerating is only needed when backend routes or models change. The
committed `frontend/src/client/*` is the source of truth for the frontend
build, so if it already reflects your change you can skip generation
entirely and just rebuild the frontend image. (The script also leaves an
`openapi.json` artifact in `frontend/` — it's safe to delete.)

### Restart everything

```bash
kubectl rollout restart deployment/platform-backend
kubectl rollout restart deployment/platform-frontend
```

### Reset the database

```bash
kubectl delete pvc platform-db-pvc
kubectl rollout restart deployment/platform-db
# Wait for DB to come up, then restart backend to re-run migrations
kubectl rollout restart deployment/platform-backend
```

### Delete everything for a hard reset

Delete deployments, services, ingresses

```bash
kubectl delete deployment platform-backend platform-frontend platform-db
kubectl delete service platform-backend platform-frontend platform-db
kubectl delete ingress platform-ingress 2>/dev/null
```

Delete configmaps and secrets

```bash
kubectl delete configmap platform-config 2>/dev/null
kubectl delete secret platform-secrets 2>/dev/null
```

Delete the database PVC (THIS DESTROYS ALL DATA)

```bash
kubectl delete pvc platform-db-pvc 2>/dev/null
```

Verify everything is gone

```bash
kubectl get all,pvc,configmap,secret,ingress | grep platform
```
