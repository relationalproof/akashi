"""Check the measurement matrix and render a Markdown summary from the raw trials."""
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
APPS = ["Akashi", "Hono-Node", "Hono-Bun", "Axum"]
TABLES = {"overlap": "重疊", "disjoint": "分離"}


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
    print("# Akashi、Hono 與 Axum 實測\n")
    print(f'{data["cpu_model"]}，Linux {data["kernel"]}。伺服器固定在 CPU {args["cpu"]}，'
          f'負載產生器使用 CPU {args["clients_cpu"]}。主機另有工作執行。\n')
    print(f'Node {data["node"]}，Bun {data["bun"]}，Hono {data["versions"]["hono"]}，'
          f'@hono/node-server {data["versions"]["@hono/node-server"]}，Axum 0.8.9，'
          f'{data["cargo"]}，{data["go"]}。Akashi 使用 Rattle O3。\n')
    print("## HTTP/1.1 keep-alive\n")
    print(f'每組測 {args["rounds"]} 輪，每輪暖身 {args["warm_ms"]} ms，再量 {args["measure_ms"]} ms。'
          f'量測期間完成 {count:,} 筆請求，每筆核對狀態碼和內容。表中各欄取單輪指標的中位數，'
          '範圍列出各輪吞吐量最低與最高值。\n')
    print("| 路由表 | 連線 | 伺服器 | req/s | req/s 範圍 | p50 μs | p99 μs |")
    print("|---|---:|---|---:|---:|---:|---:|")
    for table, app, n, m, rates in sorted(groups, key=lambda g: (g[0], g[2], -g[3]["rps"])):
        print(f'| {TABLES[table]} | {n} | {app} | {m["rps"]:,.0f} | {min(rates):,.0f}–{max(rates):,.0f} '
              f'| {m["p50_us"]:.1f} | {m["p99_us"]:.1f} |')
    print("\n## 純匹配耗時\n")
    print(f'每輪 {args["repeats"] * 4:,} 次查找，單位 ns/次。Axum 只比較 HTTP。\n')
    print("| 路由表 | Akashi | Hono-Node | Hono-Bun |\n|---|---:|---:|---:|")
    for table, label in TABLES.items():
        numbers = [f'{m["router_ns"]:.2f}' for t, app, n, m, _ in groups
                   if t == table and n == 1 and app != "Axum"]
        print("| " + label + " | " + " | ".join(numbers) + " |")
    print("\n## 固定路徑表大小與查找成本\n")
    print("| 規則數 | 建樹 μs | 線性 ns/次 | Radix ns/次 |\n|---:|---:|---:|---:|")
    for size, group in json.loads((ROOT / "scale.json").read_text())["results"].items():
        m = group["medians"]
        if any(m[k] != median(r[k] for r in group["trials"]) for k in m):
            raise ValueError(size)
        print(f'| {int(size):,} | {m["build_us"]:,.2f} | {m["linear_ns"]:,.2f} | {m["radix_ns"]:.2f} |')
    print("\n[測量方式與限制](../README.md) · [HTTP 與純匹配原始數據](comparison.json) · [規模測試原始數據](scale.json)")


if __name__ == "__main__":
    main()
