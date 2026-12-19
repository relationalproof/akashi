# Tail latency across single requests and HTTP pipelines

**Akashi keeps the 8 KiB read limit and the order returned by epoll.** We tested two alternative policies across 192 trials and 65,271,876 validated responses. Neither policy reliably improved tail latency across all three connection mixes.

The strongest result came from deferring recently large readers when 24 single-request sockets shared a worker with eight pipelined sockets. The single-request group completed more requests per second than both stock controls in 15 of 16 rounds. Its p99.9 beat both controls in 11 of 16. Compared with the first stock control, single-request p99.9 fell 12.3% in the first run and 27.6% in the replay. Total throughput changed by −1.0% and +2.2%. Burst throughput fell 3.7% and 0.7%.

At 96 singles and 32 bursts, the same p99.9 comparison changed from −5.5% to +13.5%. With 32 singles and no bursts it changed from −10.5% to +2.0%. The workload matters. In the all-single control, every request fits below both read limits and the large-reader threshold. The two identical stock runs alone differed by about 20% at p99.9.

The 2 KiB cap shifted capacity toward singles. Compared with stock, it lowered single-request p99.9 in both mixed workloads in both runs. It also cost 36.8% to 42.2% of total throughput and raised burst p99.9 by 22.7% to 93.2%. We left both policies in the benchmark directory for further study.

## Worker policies

The [poc.29 worker](../../src/runtime.rt) polls for up to 64 events at a time. For a readable connection it reads at most 8 KiB and decodes all complete requests in those bytes. It sends their replies in order. A blocked writer keeps its unsent output and switches to write readiness. The worker finishes the current event batch before polling again.

- **Stock** and **repeat** use the same executable in different processes. They give two observations of unchanged code per round.
- **Cap** [limits each socket read](cap.patch) to 2 KiB. The header, body and buffer capacity limits stay unchanged. Level-triggered epoll can report a readable socket again if unread bytes remain in the kernel.
- **Priority** [remembers the last successful read](priority.patch) on each connection. If it supplied at least 4 KiB and no write is pending, the worker saves the ready descriptor until the end of the current batch. Both groups preserve kernel order. The worker processes each saved descriptor once before the next poll. This rule uses bytes as a proxy for work. It can defer a large single request and miss a fragmented burst.

The [builder](../fairness_build.py) applies each patch in a temporary copy. Both [cap](cap.json) and [priority](priority.json) matched stock on status, ordered headers, and body for 14,922 inputs apiece. Each variant also passed the 25 single-worker [runtime tests](../../tests/runtime.py).

## What happened on the sockets

The [ordering check](../fairness_io.py) uses strace to delay entry to epoll_wait by 10 ms so two local connections can queue data. After A receives a 6,312-byte read, epoll reports A then B and priority reads B then A. After one more short read, A loses that classification. Swapping the large read to B reverses the observed preference. When both have just supplied a large read, they keep their relative order.

The first two columns of counts below summarize these two-peer observations. Separate [socket call traces](io.json) count successful reads and writes for 128 requests on one socket at each depth without injecting delays. A depth-32 batch contains 12,624 request bytes. Each of four bursts took two reads with stock and seven with cap. No timed server ran under strace.

| Build | Ready batches with two reads | Reordered | Depth 1 reads / writes | Depth 32 reads / writes |
|---|---:|---:|---:|---:|
| stock | 6 | 0 | 128 / 128 | 8 / 8 |
| cap | 9 | 0 | 128 / 128 | 28 / 28 |
| priority | 6 | 2 | 128 / 128 | 8 / 8 |

## Measuring concurrent request patterns

The [Rust client](../client/src/pipeline.rs) opens all sockets, then starts them together. A single-request connection waits for each response. A burst connection writes 32 requests together and checks all 32 responses in order before sending again. Both use the same [four JSON POSTs](../posts.py), with the first case rotated by connection. The client checks framing, status and body, including expected validation errors.

The [runner](../fairness.py) compares 32 single-request sockets, 24 singles plus 8 bursts, and 96 singles plus 32 bursts. With 128 sockets there can be more ready readers than fit in one poll. Each server runs one worker on CPU 14 or 6, with six client CPUs on 8–13 or 0–5 in the same L3 group. Each trial starts a fresh server. A 400 ms warmup uses separate connections. After a one-second window, every socket finishes its current batch and its four-case cycle. Counts and elapsed time include that drain. Raw files include completed batch counts per socket.

A latency sample spans the client write through validation of the last response in a batch. Single and burst percentiles use separate samples, in microseconds. These closed-loop clients issue more work when responses arrive sooner. Their latency includes client scheduling and excludes waiting for a scheduled arrival. Each table entry is a median across four rounds. CPU time covers the server process during the measured client run.

Each build occupies every position once per CPU and mix. The paired table uses eight comparisons per mix, matching the same CPU and round. Changes are medians of within-pair percentage changes. The A/A gap is the median absolute percentage difference of repeat versus stock. It describes observed variation on this shared host and gives no confidence bound. Wins require lower latency or higher throughput than both controls. Small differences and percentiles based on few extreme samples warrant caution.

## First run

The [first run](timing.json) starts each mix on CPU 14. Separate untimed trace checks also ran briefly on the shared host during this run.

36,817,480 checked responses in 96 trials. Host load ranged from 59.0 to 81.8.

The least active single socket completed 500 batches. The smallest single sample had 49,140 batches. The least active burst socket completed 155 batches. The smallest burst sample had 5,121 batches.

| CPU | Singles + bursts | Build | Total req/s | Single req/s | Single p99 | Single p99.9 | Burst p99 | Burst p99.9 | CPU ns/req |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 14 | 32 + 0 | stock | 199,461 | 199,461 | 1,843.2 | 3,625.6 | — | — | 2,458 |
| 14 | 32 + 0 | repeat | 211,171 | 211,171 | 1,644.6 | 4,009.4 | — | — | 2,458 |
| 14 | 32 + 0 | cap | 232,718 | 232,718 | 1,044.0 | 2,705.2 | — | — | 2,491 |
| 14 | 32 + 0 | priority | 223,628 | 223,628 | 1,291.5 | 2,986.2 | — | — | 2,482 |
| 6 | 32 + 0 | stock | 159,174 | 159,174 | 2,181.8 | 3,701.6 | — | — | 2,401 |
| 6 | 32 + 0 | repeat | 167,814 | 167,814 | 2,012.0 | 3,539.6 | — | — | 2,454 |
| 6 | 32 + 0 | cap | 195,058 | 195,058 | 1,811.9 | 3,477.3 | — | — | 2,430 |
| 6 | 32 + 0 | priority | 187,205 | 187,205 | 1,514.1 | 3,341.6 | — | — | 2,440 |
| 14 | 24 + 8 | stock | 618,923 | 87,979 | 1,559.6 | 2,643.2 | 2,062.9 | 3,095.8 | 1,056 |
| 14 | 24 + 8 | repeat | 579,656 | 81,409 | 1,893.8 | 3,786.9 | 2,387.0 | 4,659.1 | 1,092 |
| 14 | 24 + 8 | cap | 376,163 | 126,099 | 1,242.4 | 2,403.4 | 2,771.6 | 4,305.3 | 1,620 |
| 14 | 24 + 8 | priority | 589,724 | 96,404 | 1,462.3 | 2,752.2 | 2,046.2 | 3,543.8 | 1,082 |
| 6 | 24 + 8 | stock | 450,836 | 62,297 | 2,423.5 | 3,820.8 | 3,007.0 | 4,688.1 | 1,074 |
| 6 | 24 + 8 | repeat | 495,446 | 70,448 | 2,049.3 | 3,245.1 | 2,539.9 | 3,655.2 | 1,036 |
| 6 | 24 + 8 | cap | 305,935 | 101,587 | 1,842.3 | 2,937.8 | 3,829.1 | 5,030.4 | 1,607 |
| 6 | 24 + 8 | priority | 469,726 | 76,595 | 2,122.3 | 3,149.8 | 2,744.9 | 3,905.3 | 1,085 |
| 14 | 96 + 32 | stock | 588,018 | 86,290 | 3,702.0 | 6,311.2 | 5,854.8 | 8,436.0 | 1,136 |
| 14 | 96 + 32 | repeat | 595,794 | 87,420 | 3,508.0 | 6,563.7 | 5,169.5 | 10,142.9 | 1,169 |
| 14 | 96 + 32 | cap | 324,650 | 108,774 | 3,480.6 | 5,328.7 | 11,870.0 | 17,323.2 | 1,818 |
| 14 | 96 + 32 | priority | 589,548 | 91,017 | 3,733.9 | 5,494.3 | 5,926.2 | 7,837.5 | 1,189 |
| 6 | 96 + 32 | stock | 507,540 | 73,300 | 4,674.0 | 11,992.7 | 7,661.4 | 13,098.4 | 1,196 |
| 6 | 96 + 32 | repeat | 473,925 | 69,954 | 4,590.9 | 6,822.4 | 6,725.0 | 9,799.7 | 1,245 |
| 6 | 96 + 32 | cap | 300,617 | 103,955 | 4,045.7 | 6,601.8 | 12,896.8 | 18,199.1 | 1,852 |
| 6 | 96 + 32 | priority | 471,515 | 71,363 | 4,347.0 | 5,859.1 | 6,762.9 | 8,247.1 | 1,239 |

### Within-round changes

| Singles + bursts | Build | Metric | A/A gap | vs. stock | vs. repeat | Beats both |
|---:|---|---|---:|---:|---:|---:|
| 32 + 0 | cap | Single p99 | 17.6% | -23.9% | -26.2% | 4/8 |
| 32 + 0 | cap | Single p99.9 | 20.1% | -15.5% | -19.0% | 5/8 |
| 32 + 0 | cap | Total req/s | 13.3% | +14.0% | +10.3% | 5/8 |
| 32 + 0 | priority | Single p99 | 17.6% | -20.4% | -20.9% | 6/8 |
| 32 + 0 | priority | Single p99.9 | 20.1% | -10.5% | -20.6% | 4/8 |
| 32 + 0 | priority | Total req/s | 13.3% | +12.6% | +11.3% | 4/8 |
| 24 + 8 | cap | Single p99 | 18.1% | -23.7% | -18.1% | 6/8 |
| 24 + 8 | cap | Single p99.9 | 18.4% | -21.9% | -19.7% | 5/8 |
| 24 + 8 | cap | Single req/s | 10.1% | +52.8% | +58.8% | 8/8 |
| 24 + 8 | cap | Burst req/s | 8.5% | -50.2% | -48.4% | 0/8 |
| 24 + 8 | cap | Total req/s | 8.7% | -36.8% | -32.0% | 0/8 |
| 24 + 8 | cap | Burst p99.9 | 23.6% | +22.7% | +17.0% | 0/8 |
| 24 + 8 | priority | Single p99 | 18.1% | -8.4% | -5.1% | 3/8 |
| 24 + 8 | priority | Single p99.9 | 18.4% | -12.3% | -6.9% | 6/8 |
| 24 + 8 | priority | Single req/s | 10.1% | +15.5% | +15.4% | 8/8 |
| 24 + 8 | priority | Burst req/s | 8.5% | -3.7% | -5.3% | 0/8 |
| 24 + 8 | priority | Total req/s | 8.7% | -1.0% | -2.4% | 1/8 |
| 24 + 8 | priority | Burst p99.9 | 23.6% | -4.1% | +2.4% | 2/8 |
| 96 + 32 | cap | Single p99 | 6.3% | -11.7% | -12.0% | 5/8 |
| 96 + 32 | cap | Single p99.9 | 42.8% | -28.3% | -16.4% | 5/8 |
| 96 + 32 | cap | Single req/s | 5.1% | +38.1% | +47.8% | 8/8 |
| 96 + 32 | cap | Burst req/s | 5.0% | -55.7% | -51.8% | 0/8 |
| 96 + 32 | cap | Total req/s | 5.0% | -41.9% | -36.6% | 0/8 |
| 96 + 32 | cap | Burst p99.9 | 38.6% | +67.2% | +67.0% | 0/8 |
| 96 + 32 | priority | Single p99 | 6.3% | -0.6% | -1.3% | 3/8 |
| 96 + 32 | priority | Single p99.9 | 42.8% | -5.5% | -13.0% | 4/8 |
| 96 + 32 | priority | Single req/s | 5.1% | +1.9% | +6.9% | 4/8 |
| 96 + 32 | priority | Burst req/s | 5.0% | -3.3% | +0.7% | 3/8 |
| 96 + 32 | priority | Total req/s | 5.0% | -2.5% | +1.6% | 3/8 |
| 96 + 32 | priority | Burst p99.9 | 38.6% | -1.0% | -13.4% | 3/8 |

## Reversed CPU order

The [replay](replay.json) starts each mix on CPU 6 with the same executable hashes. The ordering checks ran separately from this replay.

28,454,396 checked responses in 96 trials. Host load ranged from 82.7 to 137.8.

The least active single socket completed 168 batches. The smallest single sample had 16,540 batches. The least active burst socket completed 49 batches. The smallest burst sample had 1,590 batches.

| CPU | Singles + bursts | Build | Total req/s | Single req/s | Single p99 | Single p99.9 | Burst p99 | Burst p99.9 | CPU ns/req |
|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 6 | 32 + 0 | stock | 212,890 | 212,890 | 1,679.8 | 3,229.5 | — | — | 2,394 |
| 6 | 32 + 0 | repeat | 189,124 | 189,124 | 2,277.0 | 4,753.7 | — | — | 2,398 |
| 6 | 32 + 0 | cap | 174,648 | 174,648 | 2,491.2 | 3,992.3 | — | — | 2,423 |
| 6 | 32 + 0 | priority | 184,832 | 184,832 | 2,120.7 | 3,712.0 | — | — | 2,453 |
| 14 | 32 + 0 | stock | 179,780 | 179,780 | 2,262.9 | 4,397.2 | — | — | 2,444 |
| 14 | 32 + 0 | repeat | 173,604 | 173,604 | 2,398.3 | 4,427.4 | — | — | 2,500 |
| 14 | 32 + 0 | cap | 169,387 | 169,387 | 1,967.4 | 3,282.5 | — | — | 2,513 |
| 14 | 32 + 0 | priority | 161,918 | 161,918 | 2,144.4 | 3,755.2 | — | — | 2,543 |
| 6 | 24 + 8 | stock | 607,013 | 86,124 | 1,970.3 | 4,343.7 | 2,486.6 | 4,668.0 | 998 |
| 6 | 24 + 8 | repeat | 532,088 | 75,443 | 2,362.3 | 4,174.4 | 2,958.7 | 5,169.0 | 1,030 |
| 6 | 24 + 8 | cap | 316,715 | 111,142 | 1,954.0 | 4,065.6 | 4,690.7 | 12,038.6 | 1,607 |
| 6 | 24 + 8 | priority | 565,108 | 93,197 | 1,899.0 | 3,096.7 | 2,675.0 | 3,703.2 | 1,034 |
| 14 | 24 + 8 | stock | 239,390 | 33,948 | 5,037.1 | 10,850.0 | 5,827.4 | 12,506.0 | 1,214 |
| 14 | 24 + 8 | repeat | 250,285 | 35,386 | 4,959.5 | 10,453.7 | 6,673.2 | 13,194.7 | 1,162 |
| 14 | 24 + 8 | cap | 155,169 | 52,534 | 4,317.8 | 7,689.1 | 8,204.9 | 16,471.9 | 1,816 |
| 14 | 24 + 8 | priority | 238,186 | 38,828 | 4,776.7 | 7,963.8 | 6,395.8 | 11,616.5 | 1,218 |
| 6 | 96 + 32 | stock | 471,417 | 69,092 | 5,595.1 | 8,748.0 | 8,474.2 | 12,516.8 | 1,241 |
| 6 | 96 + 32 | repeat | 380,359 | 56,818 | 6,032.2 | 8,039.0 | 9,090.1 | 10,875.6 | 1,317 |
| 6 | 96 + 32 | cap | 254,055 | 75,154 | 5,692.4 | 7,992.0 | 17,731.8 | 23,278.9 | 1,951 |
| 6 | 96 + 32 | priority | 439,488 | 67,749 | 5,433.2 | 11,491.3 | 8,188.5 | 12,885.5 | 1,272 |
| 14 | 96 + 32 | stock | 413,433 | 59,989 | 5,318.1 | 8,018.7 | 7,350.5 | 10,266.3 | 1,342 |
| 14 | 96 + 32 | repeat | 390,023 | 54,622 | 7,277.0 | 14,641.5 | 12,355.2 | 18,470.2 | 1,342 |
| 14 | 96 + 32 | cap | 140,737 | 47,002 | 8,571.5 | 13,971.3 | 28,403.0 | 30,828.9 | 2,552 |
| 14 | 96 + 32 | priority | 233,552 | 36,240 | 8,604.9 | 12,031.4 | 13,206.1 | 16,285.0 | 1,749 |

### Within-round changes

| Singles + bursts | Build | Metric | A/A gap | vs. stock | vs. repeat | Beats both |
|---:|---|---|---:|---:|---:|---:|
| 32 + 0 | cap | Single p99 | 25.0% | +16.1% | -3.6% | 3/8 |
| 32 + 0 | cap | Single p99.9 | 19.2% | +5.3% | -18.8% | 3/8 |
| 32 + 0 | cap | Total req/s | 7.2% | -13.9% | +0.9% | 2/8 |
| 32 + 0 | priority | Single p99 | 25.0% | +4.2% | -5.3% | 3/8 |
| 32 + 0 | priority | Single p99.9 | 19.2% | +2.0% | -13.4% | 2/8 |
| 32 + 0 | priority | Total req/s | 7.2% | -6.3% | -0.0% | 1/8 |
| 24 + 8 | cap | Single p99 | 13.1% | -7.3% | -10.7% | 2/8 |
| 24 + 8 | cap | Single p99.9 | 18.4% | -18.5% | -4.3% | 4/8 |
| 24 + 8 | cap | Single req/s | 9.2% | +40.5% | +43.9% | 8/8 |
| 24 + 8 | cap | Burst req/s | 9.8% | -54.6% | -54.5% | 0/8 |
| 24 + 8 | cap | Total req/s | 9.6% | -41.3% | -40.8% | 0/8 |
| 24 + 8 | cap | Burst p99.9 | 21.7% | +93.2% | +87.9% | 0/8 |
| 24 + 8 | priority | Single p99 | 13.1% | -13.8% | -11.1% | 3/8 |
| 24 + 8 | priority | Single p99.9 | 18.4% | -27.6% | -18.2% | 5/8 |
| 24 + 8 | priority | Single req/s | 9.2% | +17.8% | +17.6% | 7/8 |
| 24 + 8 | priority | Burst req/s | 9.8% | -0.7% | -1.8% | 1/8 |
| 24 + 8 | priority | Total req/s | 9.6% | +2.2% | +1.1% | 2/8 |
| 24 + 8 | priority | Burst p99.9 | 21.7% | -15.9% | -8.4% | 3/8 |
| 96 + 32 | cap | Single p99 | 35.0% | -2.4% | -1.0% | 3/8 |
| 96 + 32 | cap | Single p99.9 | 26.6% | -14.5% | -11.8% | 4/8 |
| 96 + 32 | cap | Single req/s | 21.7% | +15.0% | +13.7% | 4/8 |
| 96 + 32 | cap | Burst req/s | 20.7% | -53.6% | -61.6% | 0/8 |
| 96 + 32 | cap | Total req/s | 20.3% | -42.2% | -51.4% | 0/8 |
| 96 + 32 | cap | Burst p99.9 | 39.5% | +79.6% | +72.5% | 0/8 |
| 96 + 32 | priority | Single p99 | 35.0% | +1.9% | +0.7% | 2/8 |
| 96 + 32 | priority | Single p99.9 | 26.6% | +13.5% | -5.3% | 2/8 |
| 96 + 32 | priority | Single req/s | 21.7% | +0.2% | +2.1% | 2/8 |
| 96 + 32 | priority | Burst req/s | 20.7% | -4.1% | -4.0% | 1/8 |
| 96 + 32 | priority | Total req/s | 20.3% | -3.6% | -3.1% | 2/8 |
| 96 + 32 | priority | Burst p99.9 | 39.5% | +6.6% | -3.2% | 2/8 |

## Reproduce

Use the [test prerequisites](../../README.md#tests), Linux x86-64, taskset, and strace with TCP endpoint decoding, delay injection and --kill-on-exit support. Run from the repository root. Adjust both CPU groups to match the physical cores and L3 topology of your host.

```sh
set -eu
out=$(mktemp -d)
make rust-client
python3 -B bench/fairness_build.py --out "$out/bin"
for name in cap priority; do
    AKASHI_TEST_BINARY="$out/bin/$name/akashi_cli" python3 -B tests/runtime.py Runtime
    python3 -B bench/depth.py "$out/bin/$name/rason_server" \
        --baseline "$out/bin/stock/rason_server" --out "$out/$name.json"
done
python3 -B bench/fairness_io.py --bin "$out/bin" --out "$out/io.json"
make fairness ARGS="--bin $out/bin --out $out/timing.json"
make fairness ARGS="--bin $out/bin --group 6 0-5 --group 14 8-13 --out $out/replay.json"
python3 -B bench/fairness_report.py "$out"
```
