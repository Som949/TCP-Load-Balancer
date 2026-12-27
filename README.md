# TCP Load Balancer

A small C++17 TCP (L4) load balancer with two relay engines: a blocking
thread-per-connection baseline (`ProxyCore`) and a nonblocking Linux `epoll`
event loop (`EpollCore`, single or `-w N` independent workers). It selects a
backend per TCP connection with round robin, least connections, or consistent
hashing, health-checks backends, and optionally retries initial upstream
connect failures on another backend.

Educational systems project: it forwards opaque TCP streams (HTTP appears only
in the benchmark responder), does not terminate TLS or parse HTTP, and makes no
production-readiness claim.

## Architecture

```
client ──TCP──▶ :8080 listener ── accept ──▶ pick backend (RR / least-conn / consistent hash)
                                                │
                         ┌──────────────────────┴──────────────────────┐
                         │ default: ProxyCore                          │ -e: EpollCore
                         │ 2 blocking relay threads per connection     │ nonblocking state machine
                         └──────────────────────┬──────────────────────┘
                                                ▼
client_fd ◀── buffered relay (16 KiB lazily per direction) ──▶ backend_fd ──▶ dummy_backend :9001-9003
                                                                                   ▲
                                                   HealthChecker periodic TCP probes (-h, default 5s)
```

See [`docs/design.md`](docs/design.md) for the state machine, buffer/epoll
mask rules, failure handling, and trade-offs.

## Build

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
```

Produces `build/loadbalancer`, `build/dummy_backend`, and `build/epoll_echo`.

## Run

```bash
./build/dummy_backend 9001 &
./build/dummy_backend 9002 &
./build/dummy_backend 9003 &

# Blocking thread-per-connection (default), round robin
./build/loadbalancer -p 8080 -b 127.0.0.1:9001 -b 127.0.0.1:9002 -b 127.0.0.1:9003

# epoll single loop
./build/loadbalancer -e -p 8080 -b 127.0.0.1:9001 -b 127.0.0.1:9002 -b 127.0.0.1:9003

# epoll 4 independent SO_REUSEPORT workers
./build/loadbalancer -e -w 4 -p 8080 -b 127.0.0.1:9001 -b 127.0.0.1:9002 -b 127.0.0.1:9003
```

| Flag | Meaning |
| :--- | :--- |
| `-p PORT` | client-facing listen port (default `8080`) |
| `-a ALGO` | `round_robin` (default), `least_connections`, `consistent_hashing` |
| `-b IP:PORT` | backend (repeatable; defaults to `127.0.0.1:9001-9003`) |
| `-e` | use `EpollCore` instead of thread-per-connection |
| `-w N` | with `-e`, run N independent epoll loops on one port |
| `-h SEC` | active health-check sweep interval (default `5`) |
| `-F` | disable passive retry on initial upstream connect failure |

Send `SIGUSR1` to print backend status, active connections, and selection
counts.

## Tests and benchmarks

```bash
# Functional checks (write results/*.json)
python3 bench/test_half_close.py
python3 bench/test_algorithms.py --runs 5 --port 18080
python3 bench/test_failover.py 20 --port 18081

# Active throughput (needs wrk + backends on 9001-9003)
LB_BACKENDS="127.0.0.1:9001 127.0.0.1:9002 127.0.0.1:9003" \
  bash bench/run_bench.sh Control Epoll_Optimized Epoll_4Workers Threaded_Proxy Threaded_4Cores

# Idle connection/memory sweep
EPOLL_TARGETS_OVERRIDE="10000 20000 30000" \
THREADED_TARGETS_OVERRIDE="1000 3000 10000" \
  bash bench/run_idle_test.sh

# Detailed generated report from results/*
python3 bench/generate_report.py
```

`run_bench.sh` and `run_idle_test.sh` raise soft `RLIMIT_NOFILE` to the hard
limit and abort below `65536`: the proxy inherits that limit and would
otherwise cap at ~1023 FDs at any target connection count.

## Benchmark summary

Host i5-12450HX (12 logical CPUs), loopback, release build, 5 repetitions ×
10 s after 3 s warmup. Full method, tables, limits:
[`docs/benchmark.md`](docs/benchmark.md) and
[`docs/benchmark_report.md`](docs/benchmark_report.md).

| Mode | Median RPS @ 50 → 800 conns | P99 @ 800 ms |
| :--- | ---: | ---: |
| Control (direct to backend) | 182k → 170k | 5.37 |
| Epoll single (1 core) | 189k → 139k | 6.60 |
| Epoll 4 workers (4 CPUs) | 537k → 416k | 2.15 |
| Threaded single (1 core) | 122k → 76k | 219.75 |
| Threaded 4-core (4 CPUs) | 362k → 242k | 133.72 |

Idle capacity: epoll held 30,000 connections with 3 threads, ~0.24 KB PSS per
connection, 60,005 FDs; threaded held 10,000 with 20,005 threads, ~24.8 KB PSS
per connection, 20,004 FDs (~8 MB virtual stack per thread). Passive failover
dropped 0 probes across 20 backend-kill trials vs 3.70 ± 2.13 with only active
health checks.

## Limits

- Opaque TCP forwarding only: no HTTP/TLS awareness, no mid-stream retry, and
  the consistent-hash ring is fixed at startup.
- Loopback short-run benchmark: no soak/leak or overload-recovery claim, and
  results depend on CPU topology and pinning. One of 125 active samples
  (`Threaded_4Cores`, 800 conns) had 81 socket errors out of 2.45M requests and
  is reported as `PARTIAL`, not hidden.
- Idle memory figures are process RSS/PSS; they exclude kernel socket buffers
  and page cache. FDs grow ~2 per proxied connection.

## Docs

- [`docs/design.md`](docs/design.md) — data path, thread vs epoll models,
  state machine, failures, trade-offs.
- [`docs/benchmark.md`](docs/benchmark.md) — lean method, numbers, limits.
- [`docs/benchmark_report.md`](docs/benchmark_report.md) — full generated
  tables.
- [`docs/self-check.md`](docs/self-check.md) — ten design questions answered.
- [`docs/notes/notes.md`](docs/notes/notes.md) — study notes.
- [`docs/diagrams/index.html`](docs/diagrams/index.html) — standalone visual
  atlas of primitives, mechanisms, and code paths.
