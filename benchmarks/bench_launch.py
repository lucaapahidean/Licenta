#!/usr/bin/env python3
"""
Measure VS Code Server instance launch latency on the deployed cluster.

Two modes:
  - single  : launch N instances back-to-back, report timing distribution
  - burst   : launch N instances concurrently, report wall-clock to all-ready

Usage:
  # In one shell:
  kubectl port-forward svc/vscode-manager-service 8080:80

  # In another:
  python3 bench_launch.py single --n 10 --image c-basics
  python3 bench_launch.py burst  --n 10 --image c-basics
  python3 bench_launch.py burst  --n 20 --image c-basics
  python3 bench_launch.py burst  --n 30 --image c-basics

Outputs JSON to bench_results_<mode>_<N>.json
"""
import argparse, asyncio, json, statistics, sys, time, uuid, urllib3
import httpx

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

MANAGER   = "http://localhost:8080"
PLATFORM  = "https://platform.k8s.local"
POLL_S    = 0.5
TIMEOUT_S = 240


async def launch_and_time(client: httpx.AsyncClient, image: str, user_id: str):
    """Drive one launch end-to-end. Returns timing dict (all ms from t0)."""
    t0 = time.monotonic()

    r = await client.post(
        f"{MANAGER}/instances",
        data={"user_id": user_id, "image_name": image},
    )
    r.raise_for_status()
    body        = r.json()
    instance_id = body["instance_id"]
    token       = body["access_token"]
    url         = f"{PLATFORM}/instances/{instance_id}/?tkn={token}&folder=/workspace"
    t_api = time.monotonic()

    t_pod = None
    deadline = t0 + TIMEOUT_S
    while time.monotonic() < deadline:
        r = await client.get(f"{MANAGER}/instances/{instance_id}")
        if r.status_code == 200 and r.json().get("pod_status") == "Running":
            t_pod = time.monotonic()
            break
        await asyncio.sleep(POLL_S)
    if t_pod is None:
        return {"user_id": user_id, "instance_id": instance_id, "error": "pod-not-ready"}

    t_http = None
    while time.monotonic() < deadline:
        try:
            r = await client.get(url, follow_redirects=False)
            if r.status_code == 200:
                t_http = time.monotonic()
                break
        except httpx.HTTPError:
            pass
        await asyncio.sleep(POLL_S)
    if t_http is None:
        return {"user_id": user_id, "instance_id": instance_id, "error": "http-not-200"}

    return {
        "user_id":     user_id,
        "instance_id": instance_id,
        "t_api_ms":    round((t_api  - t0) * 1000, 1),
        "t_pod_ms":    round((t_pod  - t0) * 1000, 1),
        "t_http_ms":   round((t_http - t0) * 1000, 1),
    }


async def cleanup(client: httpx.AsyncClient, instance_ids):
    for iid in instance_ids:
        try:
            await client.delete(f"{MANAGER}/instances/{iid}")
        except httpx.HTTPError:
            pass


def stats(values):
    if not values:
        return {}
    return {
        "min":  round(min(values), 1),
        "p50":  round(statistics.median(values), 1),
        "mean": round(statistics.fmean(values), 1),
        "p95":  round(statistics.quantiles(values, n=20)[-1] if len(values) >= 20 else max(values), 1),
        "max":  round(max(values), 1),
    }


async def run_single(image: str, n: int):
    """Sequential launches — one at a time, cleaning up between each."""
    async with httpx.AsyncClient(timeout=TIMEOUT_S, verify=False) as c:
        results = []
        for i in range(n):
            uid = f"bench-seq-{i:02d}-{uuid.uuid4().hex[:6]}"
            print(f"[single] {i+1}/{n} launching as {uid}", flush=True)
            r = await launch_and_time(c, image, uid)
            print(f"  → {r}", flush=True)
            results.append(r)
            if "instance_id" in r:
                await cleanup(c, [r["instance_id"]])
                # Give the cluster a beat to release resources
                await asyncio.sleep(2)
        return results


async def run_burst(image: str, n: int):
    """Concurrent launches — all N fired at once."""
    async with httpx.AsyncClient(timeout=TIMEOUT_S, verify=False) as c:
        users = [f"bench-burst-{n:02d}-{i:02d}-{uuid.uuid4().hex[:4]}" for i in range(n)]
        t0 = time.monotonic()
        results = await asyncio.gather(
            *(launch_and_time(c, image, u) for u in users),
            return_exceptions=False,
        )
        wall_ms = round((time.monotonic() - t0) * 1000, 1)
        instance_ids = [r["instance_id"] for r in results if "instance_id" in r]
        await cleanup(c, instance_ids)
        return {"wall_ms": wall_ms, "results": results}


def summarize(label, results):
    ok = [r for r in results if "t_http_ms" in r]
    bad = [r for r in results if "error" in r]
    print(f"\n=== {label} ===")
    print(f"  total: {len(results)}   ok: {len(ok)}   failed: {len(bad)}")
    if bad:
        for r in bad:
            print(f"    FAIL {r['user_id']}: {r['error']}")
    if ok:
        for k in ("t_api_ms", "t_pod_ms", "t_http_ms"):
            print(f"  {k:>10}: {stats([r[k] for r in ok])}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["single", "burst"])
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--image", default="c-basics")
    args = ap.parse_args()

    if args.mode == "single":
        results = await run_single(args.image, args.n)
        summarize(f"sequential, N={args.n}", results)
        out = {"mode": "single", "n": args.n, "image": args.image, "results": results}
    else:
        out = await run_burst(args.image, args.n)
        out.update({"mode": "burst", "n": args.n, "image": args.image})
        summarize(f"burst, N={args.n}, wall={out['wall_ms']}ms", out["results"])

    fname = f"bench_results_{args.mode}_{args.n}.json"
    with open(fname, "w") as f:
        json.dump(out, f, indent=2)
    print(f"\nWrote {fname}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()) or 0)
