"""Lab 9 experiment: load distribution, instance failure/recovery, with vs without balancer."""

import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import requests  # noqa: E402

LB = "http://localhost:8080"
DIRECT = "http://localhost:8081"
OUT = Path(__file__).resolve().parents[2] / "docs" / "lab9" / "evidence"
INSTANCES = ["app-1", "app-2", "app-3"]


def hit(url: str) -> tuple[str, float]:
    start = time.perf_counter()
    try:
        r = requests.get(url, timeout=5)
        who = (
            r.headers.get("X-Instance-Id", "-") if r.status_code == 200 else f"HTTP {r.status_code}"
        )
    except requests.RequestException:
        who = "ERROR"
    return who, (time.perf_counter() - start) * 1000


def burst(url: str, n: int, workers: int = 1) -> tuple[Counter, list[float], float]:
    start = time.perf_counter()
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(hit, [url] * n))
    elapsed = time.perf_counter() - start
    return Counter(r[0] for r in results), [r[1] for r in results], elapsed


def docker(*args: str) -> None:
    subprocess.run(["docker", *args], check=True, capture_output=True)


def wait_healthy(port: int, timeout: float = 60) -> float:
    start = time.time()
    while time.time() - start < timeout:
        try:
            if requests.get(f"http://localhost:{port}/health", timeout=1).status_code == 200:
                return time.time() - start
        except requests.RequestException:
            pass
        time.sleep(0.5)
    raise TimeoutError(port)


def show(title: str, counter: Counter, lat: list[float], elapsed: float) -> None:
    total = sum(counter.values())
    print(f"\n--- {title} ---")
    for key in sorted(counter):
        print(f"  {key:10s} {counter[key]:4d}  ({counter[key] / total:6.1%})")
    print(
        f"  total={total} time={elapsed:.2f}s rps={total / elapsed:.0f} "
        f"avg={statistics.mean(lat):.1f}ms p95={statistics.quantiles(lat, n=20)[18]:.1f}ms"
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    phases: dict[str, Counter] = {}

    print("=== 1. Distribution across 3 instances (300 sequential requests via LB) ===")
    c, lat, el = burst(LB + "/", 300)
    show("balanced", c, lat, el)
    phases["3 up"] = c

    print("\n=== 2. Instance app-2 stopped (docker stop lab9-app2) ===")
    docker("stop", "lab9-app2")
    c, lat, el = burst(LB + "/", 300)
    show("app-2 down", c, lat, el)
    phases["app-2 down"] = c

    print("\n=== 3. Instance app-2 restored (docker start lab9-app2) ===")
    docker("start", "lab9-app2")
    print(f"  app-2 healthy again after {wait_healthy(8082):.1f}s")
    time.sleep(6)  # let nginx fail_timeout (5s) expire
    c, lat, el = burst(LB + "/", 300)
    show("app-2 restored", c, lat, el)
    phases["restored"] = c

    print("\n=== 4. With vs without balancer (1000 requests, 30 concurrent clients) ===")
    c, lat, el = burst(LB + "/items", 1000, 30)
    show("WITH balancer (3 instances)", c, lat, el)
    with_lb = (1000 / el, statistics.mean(lat))
    c, lat, el = burst(DIRECT + "/items", 1000, 30)
    show("WITHOUT balancer (single instance app-1)", c, lat, el)
    without = (1000 / el, statistics.mean(lat))

    print("\n=== 5. Failure of the only instance, no balancer (docker stop lab9-app1) ===")
    docker("stop", "lab9-app1")
    c, lat, el = burst(DIRECT + "/", 20)
    show("direct to stopped app-1", c, lat, el)
    c, lat, el = burst(LB + "/", 20)
    show("same moment, via balancer", c, lat, el)
    docker("start", "lab9-app1")
    wait_healthy(8081)
    time.sleep(6)

    print("\n=== 6. /health reports 503 on app-3 (POST /chaos?healthy=false) ===")
    requests.post("http://localhost:8083/chaos", params={"healthy": "false"}, timeout=5)
    c, lat, el = burst(LB + "/health", 30)
    show("GET /health via balancer", c, lat, el)
    requests.post("http://localhost:8083/chaos", params={"healthy": "true"}, timeout=5)
    time.sleep(6)
    c, lat, el = burst(LB + "/health", 30)
    show("after app-3 recovered", c, lat, el)

    draw_charts(phases, with_lb, without)
    print("\nSaved charts to", OUT)
    (OUT / "phases.json").write_text(json.dumps({k: dict(v) for k, v in phases.items()}))


def draw_charts(phases: dict[str, Counter], with_lb, without) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    names = list(phases)
    bottom = [0] * len(names)
    for inst in INSTANCES + ["ERROR"]:
        vals = [phases[p].get(inst, 0) for p in names]
        axes[0].bar(names, vals, bottom=bottom, label=inst)
        bottom = [b + v for b, v in zip(bottom, vals, strict=True)]
    axes[0].set_title("Requests handled per instance (300 per phase)")
    axes[0].legend()
    axes[1].bar(["with LB", "no LB"], [with_lb[0], without[0]], color=["#2a7", "#c55"])
    axes[1].set_title("Throughput, req/s (30 concurrent clients)")
    fig.tight_layout()
    fig.savefig(OUT / "lab9_charts.png", dpi=110)


if __name__ == "__main__":
    sys.exit(main())
