"""Check the measurement matrix and render a Markdown summary from the raw trials."""
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
APPS = ["Akashi", "Hono-Node", "Hono-Bun", "Axum"]
TABLES = {"overlap": "Overlapping", "disjoint": "Disjoint"}


def summarize(data):
    args = data["options"]
    rows = data["trials"]
    rounds = list(range(1, args["rounds"] + 1))
    if len(rows) != len(rounds) * len(APPS) * len(TABLES) * 2:
        raise ValueError("incomplete HTTP trials")
    for table in TABLES:
        for app in APPS:
            for n in (1, 16):
                key = f"{table} {app} c{n}"
                group = [r for r in rows if (r["table"], r["app"], r["clients"]) == (table, app, n)]
                if sorted(r["round"] for r in group) != rounds:
                    raise ValueError(key)
                for r in group:
                    if not 0 < r["p50_us"] <= r["p99_us"] or r["count"] <= 0:
                        raise ValueError(r)
                    if abs(r["rps"] * args["measure_ms"] / 1000 - r["count"]) > 0.001:
                        raise ValueError(r)
                metrics = data["medians"][key]
                for metric, value in metrics.items():
                    if median(r[metric] for r in group) != value:
                        raise ValueError((key, metric))
                yield table, app, n, metrics, [r["rps"] for r in group]


def main():
    data = json.loads((ROOT / "comparison.json").read_text())
    groups = list(summarize(data))
    args = data["options"]
    count = sum(r["count"] for r in data["trials"])
    print("# Akashi, Hono, and Axum benchmarks\n")
    print(f'The benchmark ran on a shared {data["cpu_model"]} host running Linux {data["kernel"]}. '
          f'Each server ran on CPU {args["cpu"]} and the Go client ran on CPUs {args["clients_cpu"]}. '
          'Other workloads were active. Check the throughput ranges when comparing servers.\n')
    print(f'Akashi used Rattle with O3 and one worker. We tested Hono {data["versions"]["hono"]} '
          f'on Node {data["node"]} with @hono/node-server {data["versions"]["@hono/node-server"]} '
          f'and on Bun {data["bun"]} with its native server. Axum 0.8.9 used a single-threaded Tokio runtime. '
          f'The build tools were {data["cargo"]} and {data["go"]}.\n')
    print("## HTTP/1.1 keep-alive\n")
    print(f'Each configuration ran for {args["rounds"]} rounds with a {args["warm_ms"]} ms warmup '
          f'and a {args["measure_ms"]} ms measurement window. The client checked the status and body '
          f'of all {count:,} measured GET requests. Each connection had one outstanding request. '
          'The table shows medians of the per-round metrics and the full throughput range.\n')
    print("Overlapping routes put `/users/me`, `/users/:id`, and `/users/*` under the same prefix. "
          "Disjoint routes use `/me`, `/users/:id`, and `/files/*`. Both workloads include 404 responses.\n")
    print("| Routes | Connections | Server | Req/s | Req/s range | p50 μs | p99 μs |")
    print("|---|---:|---|---:|---:|---:|---:|")
    for table, app, n, m, rates in sorted(groups, key=lambda g: (g[0], g[2], -g[3]["rps"])):
        print(f'| {TABLES[table]} | {n} | {app} | {m["rps"]:,.0f} | {min(rates):,.0f}–{max(rates):,.0f} '
              f'| {m["p50_us"]:.1f} | {m["p99_us"]:.1f} |')
    print("\n## Router lookup time\n")
    print(f'Each round measured {args["repeats"] * 4:,} lookups. Values are median nanoseconds per lookup. '
          'Akashi returns the first match. Hono can collect several matches for middleware. '
          'Axum participates only in the HTTP comparison.\n')
    print("| Routes | Akashi | Hono-Node | Hono-Bun |\n|---|---:|---:|---:|")
    for table, label in TABLES.items():
        numbers = [f'{m["router_ns"]:.2f}' for t, app, n, m, _ in groups
                   if t == table and n == 1 and app != "Axum"]
        print("| " + label + " | " + " | ".join(numbers) + " |")
    print("\n## Akashi lookup time by exact route count\n")
    print("| Routes | Build μs | Linear ns/lookup | Radix ns/lookup |\n|---:|---:|---:|---:|")
    for size, group in json.loads((ROOT / "scale.json").read_text())["results"].items():
        m = group["medians"]
        if any(m[k] != median(r[k] for r in group["trials"]) for k in m):
            raise ValueError(size)
        print(f'| {int(size):,} | {m["build_us"]:,.2f} | {m["linear_ns"]:,.2f} | {m["radix_ns"]:.2f} |')
    print("\n[Method and limitations](../README.md#benchmarks) · [HTTP and router trials](comparison.json) · [Scaling trials](scale.json)")


if __name__ == "__main__":
    main()
