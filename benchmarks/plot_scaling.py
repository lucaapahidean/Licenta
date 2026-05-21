#!/usr/bin/env python3
"""Generate a scaling-curve figure from the burst benchmark JSON files.

Usage:
    pip install matplotlib
    python3 plot_scaling.py
Produces fig_scaling.pdf in the current directory.
"""
import glob, json, os
import matplotlib.pyplot as plt

points = []
for f in sorted(glob.glob("bench_results_burst_*.json")):
    d = json.load(open(f))
    if "wall_ms" not in d:
        continue
    t_http = sorted(r["t_http_ms"] for r in d["results"] if "t_http_ms" in r)
    if not t_http:
        continue
    n = d["n"]
    p50 = t_http[len(t_http)//2] / 1000.0
    p95 = t_http[max(0, int(len(t_http)*0.95) - 1)] / 1000.0
    points.append((n, d["wall_ms"]/1000.0, p50, p95))

points.sort()
ns       = [p[0] for p in points]
wall_s   = [p[1] for p in points]
p50_s    = [p[2] for p in points]
p95_s    = [p[3] for p in points]

fig, ax = plt.subplots(figsize=(3.4, 2.2))
ax.plot(ns, wall_s, marker="o", label="wall-clock (all ready)")
ax.plot(ns, p50_s,  marker="s", label="per-instance p50")
ax.plot(ns, p95_s,  marker="^", label="per-instance p95")
ax.set_xlabel("Concurrent launches $N$")
ax.set_ylabel("Time to HTTP 200 (s)")
ax.set_xticks(ns)
ax.grid(alpha=0.3)
ax.legend(fontsize=8)
fig.tight_layout()
fig.savefig("fig_scaling.pdf")
print("Wrote fig_scaling.pdf")
