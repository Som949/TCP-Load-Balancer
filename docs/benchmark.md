# Benchmark

**Question:** what does each relay engine cost in active throughput/latency and
in idle connection capacity? This compares the blocking thread-per-connection
`ProxyCore` with the nonblocking `EpollCore` (single loop and `-w 4`).

**Scope:** loopback microbenchmark against the included small HTTP responder.
It is an educational comparison, not a production capacity claim. Full tables
and per-run artifacts: [`benchmark_report.md`](benchmark_report.md);
generated from `results/*.csv` and `results/*.json`.

## Method

- Host: Intel i5-12450HX, 12 logical CPUs (SMT P-cores `0-7`, E-cores `8-11`),
  Linux 7.3.8, release build.
- Pinning: single-loop proxy on CPU `0`, 4-worker proxy on `0-3`, `wrk` on
  `4-7`, dummy backends on `8-11`. `Control` talks directly to a backend and
  bounds what the harness/backend can deliver.
- Active: `wrk` keep-alive HTTP, concurrency `50 100 200 400 800`, 5
  repetitions per cell, 3 s warmup + 10 s measured.
- Idle: a client holds established somewhere-else connections open for 5 s;
  the harness samples the exact proxy PID (`/proc/<pid>`) before and during
  the hold. Fresh loopback source addresses avoid `TIME_WAIT` reuse.
- Limits: the proxy inherits the launching shell's soft `RLIMIT_NOFILE`; both
  harness entry points raise it to the hard limit and fail below `65536`.
  All reported rows ran with soft/hard `524288/524288`.

## Active throughput and tail latency

Median RPS across 5 runs; P99 is the median per-run P99 in milliseconds.

| Mode (CPU set) | 50 conns | 200 conns | 400 conns | 800 conns | P99 @ 50 → 800 ms |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Control (direct) | 181,853 | 184,055 | 178,793 | 170,062 | 0.30 → 5.37 |
| Epoll single (`0`) | 188,720 | 181,515 | 172,294 | 139,178 | 0.27 → 6.60 |
| Epoll 4 workers (`0-3`) | 537,216 | 542,340 | 523,132 | 416,390 | 0.13 → 2.15 |
| Threaded single (`0`) | 121,679 | 106,891 | 87,428 | 75,528 | 5.10 → 219.75 |
| Threaded 4-core (`0-3`) | 362,498 | 352,965 | 291,437 | 242,490 | 0.66 → 133.72 |

Read:
- The single epoll loop tracks the direct-control ceiling up to ~200
  connections, then drops ~26% from its own 50-connection peak by 800; its
  pinned CPU set is ~99% busy, so it is CPU-bound on one core.
- `-w 4` spreads independent epoll loops across four CPUs and pulls ahead of
  control (which is limited by the single `wrk`/backend path): ~537k RPS at 50,
  ~416k at 800, with the best tail latency.
- The threaded proxy is slowest and degrades hardest: at 800 connections it
  delivers ~76k RPS and 220 ms P99 (single), or ~242k and 134 ms P99 on four
  cores. Threaded runs also show roughly 150k–740k voluntary context
  switches/s versus near-zero for the single epoll loop, reflecting blocking
  relay threads sleeping/waking per transfer.
- Honest exception: one of five `Threaded_4Cores` 800-connection samples had
  81 socket errors out of 2,455,675 requests (~0.003%) and is marked `PARTIAL`;
  its RPS was normal (244.5k). The other 124 active rows are `PASS`.

## Idle connection capacity and memory

All six idle cells reached their target (`PASS`), active probe P50 0.03 ms, no
client failures. PSS delta per connection is process PSS growth divided by
established connections; it excludes kernel socket memory.

| Mode | Established | Threads | FDs | RSS MB | PSS MB | PSS Δ/conn |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Epoll single — 10k | 10,000 | 3 | 20,005 | 6.77 | 2.86 | 0.24 KB |
| Epoll single — 30k | 30,000 | 3 | 60,005 | 11.54 | 7.64 | 0.24 KB |
| Threaded — 1k | 1,000 | 2,003 | 2,004 | 28.72 | 24.76 | 24.8 KB |
| Threaded — 10k | 10,000 | 20,005 | 20,004 | 246.52 | 242.56 | 24.8 KB |

Read:
- Resource growth is linear in both engines: FDs are ~2 per proxied connection
  (`+` listener/epoll/eventfd overhead); threads are constant for epoll and
  ~2 per connection for the thread-per-connection engine.
- At 10k idle connections thread-per-connection uses ~100× the process PSS of
  epoll (242.6 MB vs 2.9 MB) and 20,005 threads vs 3. Its virtual size grows
  ~8.03 MB per added thread (157 GB at 10k), consistent with default pthread
  stack reservations; VmSize is address space, not resident RAM.
- The single epoll loop accepted 10k connections at ~10.4k/s but only ~5.1k/s
  by 30k; accept/setup work is serialized on one CPU. Threaded accept stayed
  near ~10k/s because setup work is spread across created threads.

## Behavior checks

| Check | Result |
| :--- | :--- |
| Passive failover (20 trials/mode) | Backend killed 2.5 s mid-stream, restarted. Active health check only (`-h 1 -F`): 3.70 ± 2.13 dropped probes (0–6). Passive retry enabled: 0.00 dropped probes in all 20 trials. |
| Routing algorithms (5 runs) | Round robin 30 new connections split 10/10/10 every run; least connections balanced new held sessions (3/3/2 with two existing); consistent hashing kept a source IP on one backend across reconnects. |
| Half-close (both engines) | Sent 1 MiB, shut down client write side, received and hash-matched all 1,048,608 response bytes. |

## Limits

- Loopback, no real upstream latency, no TLS or HTTP parsing, short 10 s
  samples: no long soak, leak check, or overload-recovery claim.
- `wrk` here reports P50/P75/P90/P99, not P95/P99.9. CPU busy is host time of
  the pinned CPU set, not proxy-only CPU utilization.
- `results/` and raw `wrk` logs are local (gitignored); the committed detailed
  report records every table derived from them.

## Reproduce

```bash
# Build (release)
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j

# Active suite (backends must be listening on 9001-9003; needs wrk)
LB_BACKENDS="127.0.0.1:9001 127.0.0.1:9002 127.0.0.1:9003" \
  bash bench/run_bench.sh Control Epoll_Optimized Epoll_4Workers Threaded_Proxy Threaded_4Cores

# Idle sweep
EPOLL_TARGETS_OVERRIDE="10000 20000 30000" \
THREADED_TARGETS_OVERRIDE="1000 3000 10000" \
  bash bench/run_idle_test.sh

# Functional checks + detailed report
python3 bench/test_half_close.py
python3 bench/test_algorithms.py --runs 5 --port 18080
python3 bench/test_failover.py 20 --port 18081
python3 bench/generate_report.py
```

The harnesses raise `RLIMIT_NOFILE` to the hard limit automatically and abort
if soft < 65536. On hosts with a low hard limit, raise it before running
(`ulimit -n 65536`); otherwise the proxy is capped at ~1023 FDs regardless of
what the target connection count requests.
