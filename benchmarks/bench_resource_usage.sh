#!/usr/bin/env bash
# Capture cluster-wide CPU/memory snapshots while a burst benchmark is running.
# Run alongside `python3 bench_launch.py burst --n 30` in another shell.
#
# Usage:
#   ./bench_resource_usage.sh > resource_usage_N30.csv
#
# Requires metrics-server in the cluster. Install if missing:
#   kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
#   kubectl patch deployment metrics-server -n kube-system --type='json' \
#     -p='[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]'

set -u

echo "epoch_s,node,cpu_m,mem_Mi,vscode_pod_count"
while true; do
    EPOCH=$(date +%s)
    PODS=$(kubectl get pods -l app=vscode-server -o name 2>/dev/null | wc -l)
    kubectl top nodes --no-headers 2>/dev/null \
      | awk -v t="$EPOCH" -v p="$PODS" '{
            cpu=$2; sub("m","",cpu);
            mem=$4; sub("Mi","",mem);
            printf "%s,%s,%s,%s,%s\n", t, $1, cpu, mem, p
        }'
    sleep 2
done
