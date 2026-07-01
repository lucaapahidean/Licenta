# AI Learning Tutor — Setup & Deployment Guide

This guide deploys the **AI Learning** Socratic tutor into the cluster and wires
it into the Learning Platform. A professor can then **enable the tutor per
assignment** and **upload a per-assignment course-PDF archive** that the tutor
cites.

The tutor is the [`ai-learning`](https://github.com/lucaapahidean/ai-learning)
VS Code extension plus its three Gemma-backed ADK agents (planner, provocateur,
feedback). The agents run as a single in-cluster `adk-agents` service; enabled
assignments install the extension into each student workspace at launch.

## Prerequisites

- Kubernetes cluster + private registry running (see `openstack-setup.md`).
- `vscode-manager` deployed (see `vscode-setup.md`).
- Learning Platform deployed (see `platform-setup.md`).
- **Gemma reachable in-cluster** via the `forti-tunnel` Service
  (see `vpn-tunnel-setup.md`). Confirm before continuing:
  ```bash
  kubectl get svc forti-tunnel
  # from k8s-cp, end to end:
  curl http://10.10.10.10:8003/v1/chat/completions \
    -H "Content-Type: application/json" \
    -d '{"model":"google/gemma-4-31B-it","messages":[{"role":"user","content":"ping"}],"max_tokens":8}'
  ```
- `buildah` and Node.js/npm on `k8s-cp` (Node is needed to package the extension
  VSIX inside the image build).
- The `ai-learning` repo cloned on `k8s-cp`. The build script defaults to a
  sibling of this repo (`~/ai-learning` next to `~/Licenta`); override with
  `AI_LEARNING_DIR` otherwise.
  ```bash
  git clone https://github.com/lucaapahidean/ai-learning.git ~/ai-learning
  ```

---

## Overview

```
student workspace pod (ai-learning extension)
   │  adkUrl  ─────────────► adk-agents-service (in-cluster)
   │  baseUrl (FIM proxy) ─►   ├─ /run, /apps/...        ─► Gemma (forti-tunnel → VPN → 10.13.0.101:8003)
   │                            ├─ /openai/v1/...  (FIM)  ─► OpenAI (key from Secret, server-side)
   │                            ├─ /ingest/{scope}        (per-assignment Chroma index)
   │                            └─ /extension/ai-learning.vsix
platform backend ── upload course archive ─► /ingest/{scope}
vscode-manager  ── injects extension + aiLearning.* settings into the pod when the assignment enables it
```

Why the FIM (code-fill) is proxied through `adk-agents` rather than called
directly: it keeps the OpenAI key out of student pods (students are root in their
pod) **and** lets the tutor work on assignments whose workspace blocks internet
egress — the in-cluster service is always reachable. `scope` is the assignment's
`vm_assignment_id` slug.

---

## 1. Create the OpenAI secret

The `adk-agents` pod holds the only copy of the OpenAI key (used for the FIM
proxy and for embedding course PDFs with `text-embedding-3-small`), plus the
shared **course token** that keeps the browser-facing PDF route private:

```bash
kubectl create secret generic adk-agents-secrets \
  --from-literal=OPENAI_API_KEY='sk-...' \
  --from-literal=GEMMA_API_KEY='EMPTY' \
  --from-literal=COURSE_ACCESS_TOKEN="$(openssl rand -hex 24)" \
  --dry-run=client -o yaml | kubectl apply -f -
```

- `GEMMA_API_KEY` is `EMPTY` — vLLM is unauthenticated, but the OpenAI client
  requires a non-empty value.
- `COURSE_ACCESS_TOKEN` gates the ingress `/ai-course` route: `adk-agents`
  requires `?token=<this>` and the platform injects the same value into each
  workspace, so students open course PDFs without a login while anonymous
  requests get `403`. Omit it only if you accept public access to the PDFs.
  Both `adk-agents` and `vscode-manager` read it from this secret, so redeploy
  both after changing it.

---

## 2. Confirm the Gemma endpoint

`k8s-manifests/adk-agents.yaml` already points the agents at the in-cluster
tunnel Service:

```yaml
GEMMA_API_BASE: "http://forti-tunnel.default.svc.cluster.local:8003/v1"
```

Do **not** change this to `10.13.0.101:8003` — that address is only reachable
from `k8s-cp`, not from the `adk-agents` pod (which lands on a worker). If your
tunnel Service lives in a different namespace, adjust the FQDN.

---

## 3. Build and push the image

The image is built from the **`ai-learning` repo** — its `agents/Dockerfile`
packages the extension VSIX (Node stage) and runs the ADK agent server (Python
stage) that serves it. The build script handles build + push + deploy:

```bash
cd ~/Licenta/server
# override AI_LEARNING_DIR=/path/to/ai-learning if it isn't ~/ai-learning
./build-adk-agents.sh
```

That script:
1. `buildah bud -f agents/Dockerfile` from the ai-learning repo root →
   `adk-agents:latest`,
2. pushes it to `registry.k8s.local/adk-agents:latest`,
3. `kubectl apply -f k8s-manifests/adk-agents.yaml`.

The vscode-manager needs the new env (`ADK_AGENTS_URL`, `AI_LEARNING_MODEL`)
added to its ConfigMap — rebuild/redeploy it so workspace pods are configured to
install the extension:

```bash
./build-vscode-manager.sh
```

---

## 4. Deploy & verify the service

If you applied the manifest manually instead of via the script:

```bash
kubectl apply -f k8s-manifests/adk-agents.yaml
```

Wait for it, then smoke-test. The simplest check execs into the pod itself (no
image to pull — it already has `python3`):

```bash
kubectl get pods -l app=adk-agents -w     # → Running

kubectl exec deploy/adk-agents -- python3 -c \
  "import urllib.request as u; print(u.urlopen('http://localhost:8000/list-apps').read().decode())"
# → ["feedback","planner","provocateur"]
```

To also exercise the in-cluster Service path (CoreDNS + kube-proxy) from another
pod, use a **fully-qualified** image — this cluster's CRI-O enforces short-name
resolution, so `curlimages/curl` fails to pull; `docker.io/curlimages/curl:latest`
works:

```bash
kubectl run adkcheck --rm -it --image=docker.io/curlimages/curl:latest --restart=Never -- \
  sh -c '
    curl -s http://adk-agents-service.default.svc.cluster.local/list-apps; echo;
    curl -s http://adk-agents-service.default.svc.cluster.local/ingest/probe/status; echo
  '
```

Check the deployment logs if `/list-apps` is empty — a Gemma/tunnel problem
shows up as connection errors there:

```bash
kubectl logs deploy/adk-agents
```

---

## 5. Apply the platform DB migration & refresh the frontend

The integration adds two assignment columns (`ai_tutor_enabled`,
`course_materials_uploaded`). The backend init container runs
`alembic upgrade head` automatically — redeploy the backend so it applies (see
`platform-setup.md` §5):

```bash
cd ~/Licenta/server/learning-platform
buildah bud -f backend/Dockerfile -t platform-backend:latest .
buildah push platform-backend:latest docker://registry.k8s.local/platform-backend:latest
kubectl rollout restart deployment/platform-backend
kubectl logs deploy/platform-backend -c migrate | grep -i upgrade   # → ... -> c0d1e2f3a4b5
```

Rebuild the frontend so the **AI tutor** toggle and the course-material upload
appear in the assignment settings dialog. The committed client already includes
the new fields; regenerate it only if you changed other routes/models (see
`platform-setup.md` §5):

```bash
buildah bud -f frontend/Dockerfile --build-arg VITE_API_URL=https://platform.k8s.local \
  -t platform-frontend:latest .
buildah push platform-frontend:latest docker://registry.k8s.local/platform-frontend:latest
kubectl rollout restart deployment/platform-frontend
```

---

## 6. Per-assignment usage (professor)

In the platform UI, open the assignment → **Settings → Edit**:

1. Tick **Enable AI tutor**.
2. Upload course materials — a `.zip`/`.tar.gz` of PDFs (or a single `.pdf`).
   The backend forwards it to `adk-agents` (`POST /ingest/{scope}`), which
   rebuilds that assignment's RAG index. Re-uploading replaces the corpus.
3. Save.

Students who launch a workspace for that assignment now get the tutor
pre-installed and configured (`Ctrl+Shift+Space` to provoke). The feedback agent
cites only this assignment's uploaded PDFs.

---

## 7. End-to-end check

1. Enable the tutor on a published assignment and upload a small PDF set.
2. As a student in that assignment's group, launch a workspace.
3. In a code file, press `Ctrl+Shift+Space` → three variants + provocations
   appear; respond to one → feedback cites the uploaded course PDFs.
4. Repeat on an assignment with **Internet Access = Blocked**: the tutor still
   works (agents + FIM both go through the in-cluster service).

---

## 8. Troubleshooting

### Tutor produces only generic provocations / no feedback
The extension degrades gracefully when the agents are unreachable. Check:
```bash
kubectl logs deploy/adk-agents
kubectl get svc forti-tunnel endpointslice -l kubernetes.io/service-name=forti-tunnel
```
A Gemma timeout points at the tunnel — re-verify `vpn-tunnel-setup.md` §3
(`ip route get 10.13.0.101` must be `dev ppp0`; the gateway pin must be on
`ens3`).

### Extension not installed in the workspace
The pod installs the VSIX at launch via `init.sh`; it needs `curl`, `unzip`, and
`python3` in the workspace image (the same `python3` the platform already uses to
register baked extensions). Inspect:
```bash
kubectl logs <workspace-pod>      # look for "installed ai-learning vX.Y.Z"
```
A failed VSIX fetch logs a non-fatal warning and the workspace still starts —
confirm `adk-agents-service` resolves from the pod and serves
`/extension/ai-learning.vsix`.

### Course references missing from feedback
Confirm the upload indexed something (exec into the pod — no image pull):
```bash
kubectl exec deploy/adk-agents -- python3 -c \
  "import urllib.request as u; print(u.urlopen('http://localhost:8000/ingest/<vm_assignment_id>/status').read().decode())"
# → {"count": <chunks>, ...}
```
`count: 0` means no PDF text was extracted (scanned/image-only PDFs don't
extract) or the archive held no PDFs.

### FIM code-fill fails
The proxy needs `OPENAI_API_KEY` in `adk-agents-secrets`. A 503 from
`/openai/v1/...` in the agents log means the key is unset.

---

## 9. Day-2 operations

```bash
# Update the agents (e.g. new extension/agent code) — rebuild + roll
cd ~/Licenta/server && ./build-adk-agents.sh
kubectl rollout restart deployment/adk-agents

# Rotate the OpenAI key
kubectl create secret generic adk-agents-secrets \
  --from-literal=OPENAI_API_KEY='sk-NEW' --from-literal=GEMMA_API_KEY='EMPTY' \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl rollout restart deployment/adk-agents

# Tear down (course indexes on the PVC are deleted with it)
kubectl delete -f k8s-manifests/adk-agents.yaml
kubectl delete secret adk-agents-secrets
```

> Course PDFs + the Chroma index live on `course-materials-pvc`. Deleting the PVC
> drops every assignment's index; professors re-upload to rebuild. The index is
> rebuilt from scratch on each upload, so removing a PDF and re-uploading drops it.
