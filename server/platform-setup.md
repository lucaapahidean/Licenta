# Platform Setup Guide (k8s-server, no Docker Compose)

## 2. Install Development Tools on k8s-server

You already have buildah/podman/skopeo. You also need:

```bash
# Python environment manager (if not already installed)
curl -LsSf https://astral.sh/uv/install.sh | sh

# Node.js + Bun (for frontend build and client generation)
sudo dnf install -y nodejs npm
npm install -g bun
```

Verify:
```bash
uv --version
bun --version
node --version
```

---

## 5. Deploy PostgreSQL to the Cluster

```bash
cd ~/server/learning-platform
kubectl apply -f k8s-manifests/platform.yaml

# Wait for PostgreSQL to be ready
kubectl get pods -l component=database -w
```

For development, port-forward PostgreSQL to localhost:

```bash
kubectl port-forward svc/platform-db 5432:5432 &
```

---

## 6. Set Up the Backend for Development

```bash
cd ~/server/learning-platform/backend
uv sync
source .venv/bin/activate

# Port-forward vscode-manager for local dev
kubectl port-forward svc/vscode-manager-service 8080:80 &

# Temporarily set local dev URLs in .env:
#   POSTGRES_SERVER=localhost
#   VSCODE_MANAGER_URL=http://localhost:8080
# (The .env already has POSTGRES_SERVER=localhost by default)
```

Edit `.env` and set `VSCODE_MANAGER_URL=http://localhost:8080` for local dev.

```bash
# Generate the initial migration
alembic revision --autogenerate -m "Initial domain models"
alembic upgrade head

# Seed the admin user
python app/initial_data.py

# Start the dev server (auto-reloads on code changes)
fastapi dev app/main.py
```

Backend running at http://localhost:8000 — verify at http://localhost:8000/docs

---

## 7. Generate the Frontend Client

This imports the FastAPI app as a Python module and extracts the OpenAPI schema.
No running server or database connection needed — just the Python environment.

```bash
cd ~/server/learning-platform/frontend
bun install
cd ..

bash scripts/generate-client.sh
```

---

## 8. Frontend Development

```bash
cd ~/server/learning-platform/frontend
echo "VITE_API_URL=http://localhost:8000" > .env
bun run dev
```

Frontend at http://localhost:5173. From k8s-client, access via SSH tunnel
or navigate to http://10.10.10.10:5173.

---

## 9. Daily Development Workflow

```bash
# Terminal 1: Port-forwards
kubectl port-forward svc/platform-db 5432:5432 &
kubectl port-forward svc/vscode-manager-service 8080:80 &

# Terminal 2: Backend (auto-reloads)
cd ~/server/learning-platform/backend
source .venv/bin/activate
fastapi dev app/main.py

# Terminal 3: Frontend (auto-reloads)
cd ~/server/learning-platform/frontend
bun run dev
```

After changing models:
```bash
alembic revision --autogenerate -m "Description"
alembic upgrade head
```

After changing routes:
```bash
bash scripts/generate-client.sh
```

---

## 10. Production Build & Deploy

### 10.1 Reset .env for production

```bash
# In .env, set cluster-internal URLs:
VSCODE_MANAGER_URL=http://vscode-manager-service.default.svc.cluster.local:80
POSTGRES_SERVER=platform-db
```

### 10.2 Build and push images

```bash
cd ~/server/learning-platform

# Backend (build from project root — Dockerfile expects this context)
buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest

# Frontend
buildah bud -f frontend/Dockerfile -t platform-frontend:latest . \
  --build-arg VITE_API_URL=https://platform.k8s.local
buildah push platform-frontend:latest docker://registry.k8s.local/platform-frontend:latest
```

### 10.3 TLS Certificate

```bash
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout platform.key -out platform.crt \
  -subj "/CN=platform.k8s.local/O=Learning Platform" \
  -addext "subjectAltName=DNS:platform.k8s.local,IP:10.10.10.50"

kubectl create secret tls platform-tls --key=platform.key --cert=platform.crt

sudo cp platform.crt /etc/pki/ca-trust/source/anchors/platform.crt
sudo update-ca-trust
echo "10.10.10.50 platform.k8s.local" | sudo tee -a /etc/hosts
```

On k8s-client, copy the cert and trust it the same way. Add the hosts entry.

### 10.4 Create secrets

```bash
kubectl create secret generic platform-secrets \
  --from-literal=POSTGRES_PASSWORD='strong-password-here' \
  --from-literal=SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  --from-literal=FIRST_SUPERUSER='admin@example.com' \
  --from-literal=FIRST_SUPERUSER_PASSWORD='strong-password-here' \
  --dry-run=client -o yaml | kubectl apply -f -
```

### 10.5 Deploy

```bash
kubectl apply -f k8s-manifests/platform.yaml
kubectl get pods -l app=learning-platform -w
```

The init container runs `scripts/prestart.sh` which handles migrations and seeding.

### 10.6 Deploy updates

```bash
# After code changes — rebuild and restart
buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest
kubectl rollout restart deployment/platform-backend
```
