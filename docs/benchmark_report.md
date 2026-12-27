# Benchmark report

**Generated:** 2026-12-18 20:55 UTC<br>
**Scope:** educational comparison of a small TCP proxy’s blocking and `epoll` implementations. These measurements do not claim production readiness or feature parity with NGINX/HAProxy.

## How to read this report

Every table below is generated from the current files in `results/`. The CSV and JSON files are the raw trial records. A row marked `PARTIAL` or `FAILED` is not a successful target run. Missing artifacts mean that suite has not been run; no estimate is substituted.

`wrk` measures HTTP request throughput over the TCP proxy. This is a short loopback microbenchmark using the included small HTTP responder, not a general proxy-performance result or production capacity test. It has no long soak, overload recovery, or process-level CPU/memory profile. `wrk 4.2.0 --latency` emits P50, P75, P90, and P99 in this setup; it does not emit P95 or P99.9. Runs with different environment or concurrency settings should be treated as separate experiments. “Pinned CPU set busy” is host CPU time for the selected CPU IDs, not CPU time attributed to the proxy process.

Final-suite coverage (2026-12-19): idle capacity, failover (20 trials per mode), routing algorithms (5 runs), half-close checks, and active throughput were rerun. Throughput coverage: 125 rows (124 PASS, 1 PARTIAL/FAILED) across 5 modes, concurrency [50, 100, 200, 400, 800], 5 repetitions

Settings: 5 repetitions; 3 s warmup; 10 s measured; concurrency 50, 100, 200, 400, 800; proxy CPUs `0` / `0-3`; load-generator CPUs `4-7`; backend CPUs `8-11`; Nginx CPUs `0`. Platform: `Linux-7.3.8-arch1-1-x86_64-with-glibc2.44`; kernel `7.3.8-arch1-1`; CPUs `12`; wrk `wrk f8eb608 [epoll] Copyright (C) 2012 Will Glozer`; raw logs `/home/pbs/Desktop/projects/tcp-load-balancer-bench/results/raw`.

## Active throughput and latency

`bench/run_bench.sh` records one row per mode, concurrency, and repetition. The table reports medians for RPS, latency, pinned CPU set use, and context switches; ranges show RPS spread. Per-thread context switches are sampled during each measurement and summed for thread IDs observed in that interval. The manifest records where the raw `wrk` output was written.

| Mode | Connections | Samples | Median RPS (range) | Median P50 (ms) | Median P90 (ms) | Median P99 (ms) | Pinned CPU set busy % | Voluntary CSW/s | Nonvoluntary CSW/s | Socket errors | Non-PASS runs |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Control | 50 | 5 | 181,853 (180,326–185,785) | 0.262 | 0.268 | 0.295 | 25.6 | — | — | 0 | 0 |
| Control | 100 | 5 | 184,584 (182,387–189,555) | 0.542 | 0.550 | 0.580 | 25.4 | — | — | 0 | 0 |
| Control | 200 | 5 | 184,055 (183,327–184,968) | 1.090 | 1.110 | 1.160 | 25.4 | — | — | 0 | 0 |
| Control | 400 | 5 | 178,793 (178,400–180,040) | 2.220 | 2.270 | 2.450 | 25.6 | — | — | 0 | 0 |
| Control | 800 | 5 | 170,062 (168,755–170,849) | 4.680 | 4.740 | 5.370 | 25.4 | — | — | 0 | 0 |
| Epoll_4Workers | 50 | 5 | 537,216 (535,158–539,883) | 0.087 | 0.109 | 0.129 | 98.4 | 15,894.0 | 31.0 | 0 | 0 |
| Epoll_4Workers | 100 | 5 | 539,144 (538,470–541,477) | 0.189 | 0.215 | 0.240 | 98.3 | 11,621.0 | 30.0 | 0 | 0 |
| Epoll_4Workers | 200 | 5 | 542,340 (539,840–543,123) | 0.382 | 0.439 | 0.482 | 99.1 | 2,113.0 | 58.0 | 0 | 0 |
| Epoll_4Workers | 400 | 5 | 523,132 (519,586–526,397) | 0.755 | 0.834 | 0.910 | 99.1 | 48.0 | 63.0 | 0 | 0 |
| Epoll_4Workers | 800 | 5 | 416,390 (415,358–417,156) | 1.910 | 2.060 | 2.150 | 99.0 | 59.0 | 54.0 | 0 | 0 |
| Epoll_Optimized | 50 | 5 | 188,720 (187,930–188,917) | 0.253 | 0.259 | 0.268 | 99.3 | 1.0 | 5.0 | 0 | 0 |
| Epoll_Optimized | 100 | 5 | 187,413 (186,558–187,514) | 0.532 | 0.541 | 0.558 | 99.3 | 1.0 | 3.0 | 0 | 0 |
| Epoll_Optimized | 200 | 5 | 181,515 (180,668–183,168) | 1.100 | 1.110 | 1.170 | 99.2 | 1.0 | 4.0 | 0 | 0 |
| Epoll_Optimized | 400 | 5 | 172,294 (171,288–172,932) | 2.310 | 2.350 | 2.670 | 99.2 | 1.0 | 5.0 | 0 | 0 |
| Epoll_Optimized | 800 | 5 | 139,178 (138,204–140,071) | 5.680 | 5.770 | 6.600 | 99.0 | 1.0 | 4.0 | 0 | 0 |
| Threaded_4Cores | 50 | 5 | 362,498 (361,354–363,363) | 0.115 | 0.228 | 0.655 | 98.5 | 724,489.0 | 106,130.0 | 0 | 0 |
| Threaded_4Cores | 100 | 5 | 372,566 (371,848–373,700) | 0.225 | 0.555 | 2.510 | 98.8 | 737,930.0 | 66,253.0 | 0 | 0 |
| Threaded_4Cores | 200 | 5 | 352,965 (352,449–355,062) | 0.479 | 1.180 | 6.890 | 99.0 | 701,226.0 | 46,723.0 | 0 | 0 |
| Threaded_4Cores | 400 | 5 | 291,437 (289,318–291,826) | 1.190 | 2.710 | 23.630 | 99.1 | 579,468.0 | 36,972.0 | 0 | 0 |
| Threaded_4Cores | 800 | 5 | 242,490 (241,413–244,521) | 2.870 | 7.040 | 133.720 | 99.1 | 479,719.0 | 32,075.0 | 81 | 1 |
| Threaded_Proxy | 50 | 5 | 121,679 (121,059–122,240) | 0.338 | 0.763 | 5.100 | 99.4 | 242,052.0 | 10,373.0 | 0 | 0 |
| Threaded_Proxy | 100 | 5 | 116,163 (115,695–116,471) | 0.748 | 1.640 | 11.850 | 99.2 | 230,753.0 | 7,406.0 | 0 | 0 |
| Threaded_Proxy | 200 | 5 | 106,891 (106,135–107,025) | 1.640 | 3.590 | 26.170 | 99.2 | 210,904.0 | 6,275.0 | 0 | 0 |
| Threaded_Proxy | 400 | 5 | 87,428 (87,001–87,636) | 4.030 | 8.430 | 67.000 | 99.3 | 173,009.0 | 7,902.0 | 0 | 0 |
| Threaded_Proxy | 800 | 5 | 75,528 (75,040–75,806) | 9.360 | 18.020 | 219.750 | 99.5 | 149,478.0 | 7,491.0 | 0 | 0 |

## Idle connection capacity

`bench/run_idle_test.sh` measures the exact proxy PID before and during the hold. The client runs outside the proxy container, each cell uses fresh loopback source addresses to avoid earlier sockets in `TIME_WAIT`, and the harness records process threads, RSS, PSS, virtual size, file descriptors, open-file limits, client failures and proxy-container cgroup deltas. Host-mode cgroup fields are blank because the proxy and client share a host cgroup. `Established` is the actual number opened. `PASS` requires reaching the target and passing the active probe; `PARTIAL` means the target was missed while the probe worked; `FAILED` means the probe or proxy measurement failed. The per-connection PSS delta is process PSS growth divided by the established count, not total kernel memory per socket. A sampler issue is reported separately so resource exhaustion is not hidden as a proxy measurement.

| Mode | Target | Established | Conn/s | Threads base→load | RSS base→load (Δ MB) | PSS base→load (Δ MB) | VmSize base→load (GB) | FDs base→load | PSS Δ/connection (KB) | Cgroup Δ MB | nofile soft/hard | Probe P50 ms | Client failures | Sampler issue | Status |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :--- | :--- |
| Epoll_Optimized | 10000 | 10000 | 10436 | 3→3 | 4.43→6.77 (2.33) | 0.53→2.86 (2.33) | 0.09→0.09 | 5→20005 | 0.24 | — | 524288/524288 | 0.03 | {} |  | PASS |
| Epoll_Optimized | 20000 | 20000 | 6187 | 3→3 | 4.43→9.07 (4.63) | 0.53→5.16 (4.63) | 0.09→0.09 | 5→40005 | 0.24 | — | 524288/524288 | 0.03 | {} |  | PASS |
| Epoll_Optimized | 30000 | 30000 | 5093 | 3→3 | 4.45→11.54 (7.09) | 0.54→7.64 (7.09) | 0.09→0.09 | 5→60005 | 0.24 | — | 524288/524288 | 0.03 | {} |  | PASS |
| Threaded_Proxy | 1000 | 1000 | 10296 | 3→2003 | 4.47→28.72 (24.25) | 0.51→24.76 (24.25) | 0.16→16.36 | 4→2004 | 24.83 | — | 524288/524288 | 0.03 | {} |  | PASS |
| Threaded_Proxy | 3000 | 3000 | 10358 | 3→6003 | 4.45→77.08 (72.63) | 0.50→73.14 (72.63) | 0.16→47.62 | 4→6004 | 24.79 | — | 524288/524288 | 0.03 | {} |  | PASS |
| Threaded_Proxy | 10000 | 10000 | 9776 | 3→20005 | 4.47→246.52 (242.05) | 0.51→242.56 (242.05) | 0.16→157.06 | 4→20004 | 24.79 | — | 524288/524288 | 0.03 | {} |  | PASS |

At the 10,000 target, epoll established 10000 connections (RSS 6.77 MB, PSS 2.86 MB, VmSize 0.09 GB); thread-per-connection established 10000 (RSS 246.52 MB, PSS 242.56 MB, VmSize 157.06 GB). That threaded VmSize increase averages about 8.03 MB per added thread, consistent with per-thread stack reservations. VmSize is virtual address space; it is not physical RAM usage. RSS and PSS are resident process memory, and neither includes kernel TCP socket memory. The threaded row is PASS; its active-probe result and incomplete responses are shown in the table.

## Backend failure and recovery

`bench/test_failover.py` kills and restarts backend 2 during a scheduled stream of requests. `Dropped` counts failed probes after the kill, including recovery. The latest failed probe time is shown only for trials with a failure before backend restart; the first successful request routed back to backend 2 is measured after restart. These are request-observation times, not direct health-check timer readings. The JSON contains each probe timestamp and outcome.

| Mode | Trials | Mean dropped probes (SD) | Drop range | Median last failed probe after kill (s) | Median first probe to recovered backend after restart (s) | Trials with pre-restore failures | Trials with observed re-entry |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| active_only | 20 | 3.70 ± 2.13 | 0–6 | 0.516 | 0.492 | 19 | 20 |
| passive | 20 | 0.00 ± 0.00 | 0–0 | not observed | 0.709 | 0 | 20 |

## Routing algorithm checks

`bench/test_algorithms.py` records backend identity in the responder header and asserts the observed properties. These are behavior checks, not statistical proof of universal distribution quality.

| Algorithm | Trials | Observed outcome |
| :--- | ---: | :--- |
| Round robin | 5 | 30 new connections split 10/10/10: True |
| Least connections | 5 | New held sessions balanced around two existing sessions: True |
| Consistent hashing | 5 | Same source IP retained its backend over reconnects: True |

## TCP half-close and buffered response check

`bench/test_half_close.py` sends a 1 MiB request, shuts down only the client write side, and verifies that the proxy drains the complete backend response before closing. This checks byte preservation for this test case; it is not a broad protocol-conformance suite.

| Proxy mode | Request bytes preserved | Response bytes drained | Hash matched | Result |
| :--- | ---: | ---: | :---: | :---: |
| threaded | 1,048,576 | 1,048,608 | True | PASS |
| epoll | 1,048,576 | 1,048,608 | True | PASS |

## Reproduce

Start the Compose services and build the binaries into their shared volume first. Run throughput inside the container where `wrk` is installed; run the remaining checks from the repository root:

```bash
docker compose exec -T loadbalancer bash -c '/app/bench/run_bench.sh'
./bench/run_idle_test.sh
python3 bench/test_failover.py 20 --port 18081
python3 bench/test_algorithms.py --runs 5 --port 18080
python3 bench/test_half_close.py
python3 bench/generate_report.py
```

The throughput suite needs `wrk`; the idle and fault-injection suites need Linux socket support and adequate file-descriptor limits. CPU pinning can be changed with `PIN_PROXY_1CORE`, `PIN_PROXY_4CORE`, and `PIN_LOADGEN`.
