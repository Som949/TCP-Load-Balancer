# Design

A TCP (L4) load balancer: it accepts client TCP connections, picks a backend at
connection time, and relays bytes in both directions. It never parses
application payloads; HTTP appears only in the benchmark responder. Source:
`src/`.

## Data path

```
                    port 8080 (SO_REUSEADDR, SO_REUSEPORT)
client ──TCP──▶ listener ── accept ──▶ Session { client_fd, backend_fd }
                                          │
                                          │ select_backend(backends, client_ip)
                                          ▼
                 ┌─────────────────────────────────────────────┐
                 │ RoundRobin | LeastConnections |             │
                 │ ConsistentHashing   (skip DOWN backends)    │
                 └───────────────────┬─────────────────────────┘
                                     │ connect (nonblocking, SO_ERROR)
                                     ▼
client_fd ◀── relay with c2b/b2c buffers ──▶ backend_fd ──TCP──▶ dummy_backend
                                                                  :9001-9003
                                                                     ▲
                                       HealthChecker: sequential TCP connect
                                       probes every -h seconds (default 5 s)
```

`main.cpp` builds one shared `std::vector<Backend>` and one shared
`LbAlgorithm` object, starts `HealthChecker`, then starts either a `ProxyCore`
(default) or an `EpollCore` (`-e`, optionally `-w N`). `Backend` state
(`status`, `active_connections`, `backend_selections`) is atomic/shared across
workers; the health checker mutates the same objects the routing code reads.

## Thread model vs epoll model

### `ProxyCore` — blocking, thread per connection (default)

- `ProxyCore::start()` runs the `accept()` loop in the main thread and spawns
  one detached `std::thread` per accepted client.
- The handler chooses a backend, connects with the socket temporarily
  nonblocking and a `poll` wait (250 ms timeout), restores blocking flags,
  increments `active_connections`, then spawns a second thread for the
  backend→client direction and runs client→backend on the handler thread.
  That is **~2 OS threads per proxied connection**.
- `ProxyCore::relay_traffic()` reads with blocking `recv()` into an 8 KiB stack
  buffer and writes all bytes with a `send()` loop (partial sends handled).
- Both threads share a `ConnectionTracker` via `shared_ptr`; its destructor is
  the single place that closes both fds and decrements `active_connections`
  after both directions finish. On fatal error a relay calls
  `shutdown(..., SHUT_RDWR)` to wake the peer thread; on clean EOF it calls
  `shutdown(to_fd, SHUT_WR)` to preserve half-close and still drain the other
  direction.
- There are no per-session locks: each thread owns one direction; shared
  tracking is refcounted, and backend counters are atomic.

### `EpollCore` — single-thread event loop (`-e`)

- One nonblocking listener and one epoll instance per loop. Accept drains until
  `EAGAIN`, because one readiness event can cover several queued handshakes.
- `sessions` maps both `client_fd` and `backend_fd` to the same
  `shared_ptr<Session>`; `pending_connects` holds sessions whose upstream
  nonblocking `connect()` returned `EINPROGRESS`.
- `-e -w N` starts N independent `EpollCore` instances (not a shared pool),
  each with its own listener (`SO_REUSEPORT` lets the kernel spread new
  connections) and epoll fd, pinned to CPU `i` in `main.cpp`. They share the
  algorithm instance and backend list.
- All session mutation stays on the loop thread, so `Session` and its buffers
  need no locks.

### Per-session buffers and epoll state machine

Each `Session` owns two lazily allocated 16 KiB `Buffer`s:
`c2b_buffer` (client→backend) and `b2c_buffer` (backend→client). They are
allocated when bytes arrive and freed when flushed, so idle connections do not
pay for them.

`EpollCore::update_session_epoll()` recomputes both interest masks:

- **Client fd:** `EPOLLIN` only while client read is open and `c2b_buffer` has
  space; `EPOLLOUT` only while `b2c_buffer` is non-empty.
- **Backend fd:** `EPOLLIN` only while backend read is open and `b2c_buffer`
  has space; `EPOLLOUT` while a connect is pending or `c2b_buffer` is
  non-empty.

Transitions:

1. **Accept:** register client `EPOLLIN`; choose backend; create nonblocking
   backend socket; `connect()`.
   - Immediate success: mark connected, flush any buffered client bytes.
   - `EINPROGRESS`: register backend `EPOLLIN|EPOLLOUT`, add to
     `pending_connects`.
   - Immediate error: if passive failover is on, mark backend `DOWN` and retry
     another backend (budget: at most one attempt per configured backend per
     session, tracked by `failover_retries`).
2. **Connect completion:** backend `EPOLLOUT` fires; read
   `getsockopt(SO_ERROR)`. Zero means connected: clear pending, flush buffered
   bytes, recompute masks. Non-zero means failure: mark `DOWN`, clean up the
   fd/counter, retry or close. A `connect_timeout_ms` of 250 ms is enforced by
   waking `epoll_wait` every 50 ms while `pending_connects` is non-empty,
   closing/retrying sessions past the deadline (a blackholed SYN cannot pin a
   session for the kernel's long timeout).
3. **Read readiness:** `handle_client_read` / `handle_backend_read` lazily
   allocate the buffer, `compact()` if the tail is full, `recv()` once, and try
   one immediate `send()` to the peer. If the send is partial or `EAGAIN`, the
   remaining bytes stay queued and the peer gets `EPOLLOUT`; otherwise the
   buffer is freed. `recv()==0` or a real error marks that direction's
   `*_read_closed` (not a close yet).
4. **Half-close:** once a read side is closed and its outgoing buffer is empty,
   `shutdown(peer_fd, SHUT_WR)` sends FIN to the peer while the opposite
   direction keeps draining. `check_session_done()` closes the session only
   when both read sides are closed and both buffers are empty.
5. **Write readiness:** `handle_client_write` / `handle_backend_write` sends
   from the non-empty buffer, consumes bytes, frees the buffer when empty,
   applies any deferred `SHUT_WR`, and recomputes masks. `EAGAIN` leaves the
   buffer and `EPOLLOUT` armed.
6. **Teardown:** `close_session()` is idempotent (`fully_closed` latch): remove
   from `pending_connects`, decrement `active_connections` once, delete epoll
   entries before closing fds, erase `sessions` entries, and mark closed. Error,
   EOF, timeout, and failed-`epoll_ctl` paths can converge here safely.

### Routing algorithms (`src/lb_algorithms/`)

- **RoundRobin:** shared atomic counter; `fetch_add(1) % N`, tries at most N
  candidates so an all-DOWN pool terminates.
- **LeastConnections:** mutex around the selection scan so concurrent callers
  do not all observe and pick the same least-loaded backend; it reads atomic
  `active_connections` (updated outside the lock during setup/teardown).
- **ConsistentHashing:** fixed `std::map<size_t,size_t>` ring built at startup
  with 100 virtual nodes per backend (`ip:port#i`, `std::hash`); lookup takes
  `lower_bound(hash(client_ip))` and walks clockwise (wrapping) past DOWN
  backends. Pool membership changes are not rebalanced at runtime.

### Health checking and failover (`src/health_checker/`)

`HealthChecker` runs a background thread that sequentially probes each backend
with a short-lived nonblocking TCP `connect()` (2 s poll timeout), then sleeps
`interval_seconds` (default 5) between sweeps. It only logs status transitions.
It proves an endpoint completes a TCP handshake, not that the application
above it works.

Passive failover is on by default (`-F` disables it): if an initial upstream
connect fails (refused, unreachable, timeout, or DNS resolution failure), the
proxy marks that backend `DOWN` and retries the next candidate, at most once
per backend per session. Mid-stream bytes are never retried.

## Failure handling per engine

- **Threaded engine:** peer teardown and half-close across two blocking relay
  threads. The shared `ConnectionTracker` makes close/decrement exactly-once,
  and `shutdown()` wakes the opposite thread stuck in `recv()`/`send()` (plain
  `close()` on one fd would not interrupt a blocked call on the same socket
  while the other reference lives).
- **Epoll engine:** a backend that accepts nothing (blackholed SYN) without
  blocking every other session. `pending_connects` plus the 50 ms poll tick and
  `connect_timeout_ms` bounds each attempt, and passive retry moves to another
  backend; source readiness is disabled when the destination buffer is full so
  one slow peer cannot consume unbounded memory or starve the loop.

## Trade-offs

| | Threaded (`ProxyCore`) | Epoll (`EpollCore`, `-w N`) |
| :--- | :--- | :--- |
| Code model | Straight-line blocking relay | Event state machine + two buffers |
| Per idle connection | ~2 threads, ~24.8 KB PSS, ~2 fds | 0 extra threads, ~0.24 KB PSS, ~2 fds |
| Active cost | Blocking sleep/wake per transfer; hundreds of thousands of context switches/s | Fewer switches; one loop is CPU-bound on one core |
| Tail latency | Grows sharply at high concurrency (220 ms P99 at 800 on one core) | 2.15 ms P99 at 800 with 4 workers |
| Scaling | More cores help, but thread memory/scheduling dominates | `-w N` spreads accept/relay over cores; long-lived connections stick to the accepting worker |
| Failure handling | `shutdown()` to unblock peer thread | 250 ms connect timeout via epoll tick; explicit backpressure gating |
| Main risk | Per-connection thread cost and teardown races | State-machine complexity (mask recomputation, half-close queues, idempotent close) |

Measured evidence for these trade-offs is in [`benchmark.md`](benchmark.md).

## Open question

Why the single-loop epoll run samples ~1 voluntary context switch/s under
active load while the 4-worker run shows thousands at low concurrency. Likely
`epoll_wait` rarely sleeps when continuously ready on one loop, or the
per-thread switch sampler observes sleep/wake differently at low load; I have
not isolated which. I therefore treat context-switch counts as descriptive,
not as a precise CPU-cost model.
