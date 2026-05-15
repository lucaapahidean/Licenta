# Benchmarks

Two scripts that quantify what the IEEE reviewers asked about:

- **`bench_launch.py`** — deployment time per environment (sequential) and
  system scalability (concurrent burst launches).
- **`bench_resource_usage.sh`** — node CPU/memory while bursts are running,
  so the scalability figure has a "cost per concurrent user" axis.

Both target the deployed cluster at `platform.k8s.local` on OpenStack.

## Setup (once, on k8s-cp)

```bash
# Install metrics-server (needed for `kubectl top`)
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl patch deployment metrics-server -n kube-system --type='json' \
  -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'

# Wait for it to be ready
kubectl -n kube-system wait --for=condition=available deploy/metrics-server --timeout=120s
kubectl top nodes   # smoke test

# Python deps
python -m venv .venv
source .venv/bin/activate
pip install --user httpx urllib3

# Warm the c-basics image onto BOTH workers so cold-pull doesn't dominate
# (do this by launching, then deleting, one instance per worker — or just
# use crictl pull on each worker)
for h in k8s-w1 k8s-w2; do
  ssh fedora@$h "sudo crictl pull registry.k8s.local/c-basics:latest"
done
```

## Running

In one shell on `k8s-cp`:

```bash
kubectl port-forward svc/vscode-manager-service 8080:80
```

In another shell, also on `k8s-cp`:

```bash
cd ~/Licenta/benchmarks

# 1. Per-environment deployment time (sequential, N=10)
python3 bench_launch.py single --n 10 --image c-basics

# 2. Concurrent scalability sweep
for N in 1 5 10 20 30; do
  python3 bench_launch.py burst --n $N --image c-basics
  sleep 30   # let the cluster settle between bursts
done

# 3. Bonus: resource usage during a heavy burst
./bench_resource_usage.sh > resource_usage_N30.csv &
sleep 5
python3 bench_launch.py burst --n 30 --image c-basics
kill %1
```

Each run produces a `bench_results_<mode>_<N>.json` with raw per-instance
timings. Share those JSONs back with the LaTeX co-author and they get
plugged into the Performance Evaluation tables and figures.

## What the numbers mean

- `t_api_ms`  — time the manager took to create the K8s resources and reply.
  Pure control-plane / API server overhead.
- `t_pod_ms`  — time for the pod to reach `Running` phase. Adds image-pull
  (zero if warmed) and container startup.
- `t_http_ms` — end-to-end: time until VS Code Server answers HTTP 200 on
  the ingress URL. This is what the student actually experiences.

For the scalability sweep, the `wall_ms` field in the burst output is the
time from "fired all N requests" to "all N usable". That's the natural
scaling metric for the paper.
