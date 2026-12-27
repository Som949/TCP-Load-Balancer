# Study notes — TCP load balancer

Short, code-tied notes on what we've built (through Step 8a) and studied
(Step 8b: V1's epoll engine). Grow this as steps land; don't pre-write the
future.

---

## Part I — C++ / OOP foundations (Steps 1–7)

### 1. Why the routing policy is a base-class pointer

```cpp
// src/main.cpp:50-63
std::shared_ptr<LbAlgorithm> algo;
if (config.algorithm == "least_connections")
  algo = std::make_shared<LeastConnections>();
else if (config.algorithm == "round_robin")
  algo = std::make_shared<RoundRobin>();
else if (config.algorithm == "consistent_hashing")
  algo = std::make_shared<ConsistentHashing>(config.backends);
else
  algo = std::make_shared<RoundRobin>();

// src/proxy_core/proxy_core.cpp:77
Backend *selected_backend = algorithm->select_backend(backends, client_ip);
```

`LbAlgorithm` is an abstract interface (one pure virtual). `ProxyCore` never
sees `RoundRobin` or `LeastConnections`; it only knows the base type.

The if/else still exists — it just moves from every consumer into `main.cpp`:

| | no polymorphism | polymorphism |
|---|---|---|
| who picks the algorithm | every core | `main.cpp` only |
| edits per new algorithm | algorithms × consumers | 1 include + 1 branch |
| per-connection cost | N compares (or jump table) | 1 indirect call |

The branch runs **once at startup**. The accept loop runs per connection and
contains no algorithm name at all.

Honest failure mode: the chain is a manual list, so a forgotten branch makes
`-a foo` silently fall back to round robin.

### 2. Static type vs dynamic type (vtable)

```
LeastConnections object:
  +0   vptr ──► vtable for LeastConnections
                  [0] ~LeastConnections
                  [1] select_backend ──► LeastConnections::select_backend
  +8   mtx
```

- **static type**: what the compiler sees — `LbAlgorithm*`, fixed at compile time.
- **dynamic type**: what exists — `LeastConnections`, fixed by whichever
  constructor ran.
- `algorithm->select_backend(...)` compiles to "load vptr, call slot 1", once.
  The call site never knows the concrete type.
- Compiler prepares code for *all* algorithms; only **one object** is created
  per process, whichever branch ran. Empty polymorphic base = 8 bytes (vptr).

**The upcast is not an allocation** (verified: same address, one ctor call):

```cpp
std::shared_ptr<RoundRobin> concrete = std::make_shared<RoundRobin>(); // construct
std::shared_ptr<LbAlgorithm> algo = concrete;                          // upcast, no alloc
```

`main.cpp:50-63` does both on one line (`make_shared` then store into
`shared_ptr<LbAlgorithm>`). The handle is copied into `ProxyCore` (ctor param →
member) but always points at the same object.

A base pointer cannot reach derived members (`algo->mtx` doesn't compile), and
copying by value slices: `LbAlgorithm x = LeastConnections{};` keeps only the
base subobject.

### 3. `= default` and `override`

```cpp
LeastConnections() = default;
~LeastConnections() override = default;
Backend *select_backend(...) override;
```

- `= default`: compiler-generated body, written out as documentation.
- `override`: a **compile-time check** that a matching virtual exists in the
  base. It does not make anything virtual (the derived dtor already is, because
  the base's is). Without it, a signature typo creates a new function that is
  never called through the base pointer.

### 4. Virtual destructor

```cpp
LbAlgorithm *p = new RoundRobin();
delete p;   // non-virtual dtor: ~RoundRobin never runs
```

Verified with a test program: with `virtual ~Base`, `~Derived` runs; without
it, only `~Base` runs (GCC warns `-Wdelete-non-virtual-dtor`). Formally UB; in
practice member destructors are skipped.

**Correction I had to make:** `shared_ptr` is not why the virtual destructor is
needed. `make_shared<RoundRobin>()` stores the deleter for `RoundRobin` in the
control block, so it destroys the right type anyway. The virtual destructor
matters for raw `delete base_ptr` and `unique_ptr<Base>(new Derived)`.

Rule here: base declares `virtual ~LbAlgorithm() = default;`, every derived
declares `~X() override = default;` so the compiler re-checks the base.

### 5. Why `shared_ptr` and not `unique_ptr`

Today `unique_ptr` would be enough — `ProxyCore` is the only owner. It is
`shared_ptr` because the epoll worker mode (`-e -w N`) will copy the handle
into N worker threads that must share **one** algorithm instance (round-robin
counts once per process, not per worker). A raw pointer would need `main` to
outlive the workers; a `unique_ptr` can't be copied into lambdas.

### 6. Bug post-mortem: `const int server_fd` shadowing

At step 2 (`eca6a92`), `start()` opened a **new local** instead of the member:

```cpp
void ProxyCore::start() {
  const int server_fd = socket(AF_INET, SOCK_STREAM, 0);   // shadows the member
```

The member stayed `-1`, so `~ProxyCore()`'s `if (server_fd >= 0) close(...)`
never fired: the listening socket leaked. The `const` also left error paths
nothing to reset.

Fix (`proxy_core.cpp:28`, `:46-47`, `:52-53`): assign the member, and
`close()` + `server_fd = -1` on bind/listen failure (master leaks there).

Two details worth saying in an interview:

1. **`-Wall -Wextra -Werror` does not catch this.** `-Wshadow` does — verified
   on the same snippet. Prevention is a compiler flag in CI, not discipline.
2. Resetting to `-1` keeps the destructor idempotent.

### 7. Header check gotcha

Compiling a header directly as the main file fails under `-Werror`:

```
error: '#pragma once' in main file [-Werror=pragma-once-outside-header]
```

That is the check's fault, not the code's. Include it from a throwaway TU:

```bash
printf '#include "lb_algorithms/least_connections.h"\n' > /tmp/hdr_check.cpp
g++ -std=c++17 -Wall -Wextra -Werror -Wpedantic -Isrc -fsyntax-only /tmp/hdr_check.cpp
```

---

## Part II — Health checker (Step 6)

### 8. Health probe: non-blocking `connect` + `poll`

`src/health_checker/health_checker.cpp` — `check_backend` / `check_loop`.

#### Why not a plain blocking `connect()`

A blocking `connect()` to an unreachable host does not fail fast. It waits for
the kernel's SYN retransmission schedule to exhaust itself. On Linux the
default is `tcp_syn_retries = 6`, i.e. roughly 1+2+4+8+16+32+64 ≈ 127 seconds
(~2 minutes) before `ETIMEDOUT`.

The sweep is sequential and lives in a single thread, so that cost multiplies:
3 dead backends = 6+ minutes during which **no** backend is re-checked, every
status goes stale, and `~HealthChecker` (which joins) blocks for that whole
time.

`O_NONBLOCK` + `connect()` turns it into an immediate `EINPROGRESS`; the kernel
still performs the handshake in the background, and `poll()` tells you when to
collect the result.

```
socket() -> fcntl(F_SETFL, O_NONBLOCK) -> connect()
                                            |
                              0 ────────────┴────────── EINPROGRESS
                              |                             |
                          is_up = true              poll(POLLOUT, 2000 ms)
                                                             |
                                                    >0 ──────┴────── 0 / timeout
                                                     |                  |
                                            getsockopt(SO_ERROR)   is_up stays false
                                                     |
                                            0 -> connected
                                            else -> refused / unreachable
```

#### `poll() > 0` does not mean "connected"

Readiness means "some state change happened", and a refused connection is a
state change: the kernel immediately sets `POLLERR`/`POLLHUP` and `poll()`
returns 1 without waiting for the timeout. Only
`getsockopt(sock, SOL_SOCKET, SO_ERROR, ...) == 0` distinguishes "handshake
completed" from "handshake rejected".

Skipping the `getsockopt` step is the classic bug here: **every dead backend
would be reported UP**, and the health checker becomes a no-op that always says
healthy.

Also: `SO_ERROR` is read-and-clear. Read it once; a second read returns 0.

#### Why `poll` and not `select`

`select` *looks* better at first — it is the older, more famous API, the
`FD_ZERO`/`FD_SET` idiom reads cleanly, and its `timeval` offers microsecond
timeouts. The reasons `poll` wins here are structural, not stylistic:

| | `select` | `poll` |
|---|---|---|
| fd limit | `fd_set` is a fixed bitmap of `FD_SETSIZE` (1024) **bits** | none, an array of `struct pollfd` |
| what the limit counts | the fd **number**, not how many you watch | only the number of entries |
| exceeding it | `FD_SET` writes past the end of your `fd_set` → stack corruption, no error | impossible |
| per-call cost | O(highest fd number); all three sets must be rebuilt every call | O(number of entries); only `revents` changes |
| arguments | fd sets are in/out: the kernel modifies them, so re-init each call | `timeout` is untouched |
| portability | POSIX + Windows Winsock | POSIX (`WSAPoll` on Windows is historically buggy) |

The decisive point is the first three. **fd numbers are process-global.** In a
load balancer holding thousands of accepted client sockets, a fresh `socket()`
for a probe can easily return a number far above 1024 — even though this code
only ever watches *one* descriptor. At that point `select` is not "slower", it
is undefined behavior: glibc's `FD_SET` macro writes past the caller's
`fd_set` with no bounds check. So `select` is safe here only by accident (the
process happens to have fewer than 1024 fds open), and the entire purpose of a
health checker is to keep working while the process is under load.

`poll` also scales with *count* rather than *value*: watching 1 fd costs 1
entry whether that fd is 3 or 30000.

Why not `epoll`: epoll pays off when long-lived descriptors are registered
**once** and waited on many times — exactly the Step 8 proxy core. A probe
socket is created, waited on once, destroyed; an epoll instance per probe would
be strictly more work than `poll` on a one-element array.

Why not `SO_SNDTIMEO` with blocking sockets: send/recv timeouts do not bound
`connect()`; they only apply after a connection exists.

#### What the probe actually proves

- A **separate, short-lived socket** — no client session state is touched, and
  a probe can never be confused with a proxied connection.
- It proves the **TCP handshake completes**. That is all. A backend that
  accepts and then returns garbage, or whose worker pool is exhausted, still
  reports UP. That is the documented ceiling of an L3/L4 active check: it
  answers "is something listening and reachable", not "is the app healthy".
- The probe itself *is* traffic: the backend sees a connect/close pair every
  interval. With the epoll backend that is real churn, which is why the
  interval is in seconds and why passive failover (retry on a failed upstream
  connect) is a separate mechanism rather than a faster probe.

Verified with `-h 2` (2026-12-14): a killed backend is reported DOWN within
~2 s (the refused handshake sets `POLLERR`, so `poll` returns immediately); a
blackholed address (`192.0.2.1`) is reported DOWN after the 2 s poll timeout —
that exercises the `EINPROGRESS` branch, which a refused connection never does;
restarting the backend flips it back to UP on the next sweep.

#### What the probe cannot see

- **`connect()` succeeds through the listen backlog**, not through the
  application. A backend whose accept loop is blocked still probes UP. Concrete
  repro with the blocking `dummy_backend` (one client at a time): hold
  `nc 127.0.0.1 9191` open, send `SIGUSR1`, and 9001 still reads
  `Status: UP` while the process is stuck in `recv()` on that client. Real
  requests in that state queue in the backlog and stall — the checker says
  healthy. Measured: with `nc` holding the only session, `curl -m 2` exits 28
  after 2.0 s, while stats report `Status: UP | Active Conns: 2`.
- Application-level health is invisible: exhausted worker pool, 500s, DB down,
  a process accepting but never replying. All read as UP.
- **Do not "fix" this by sending an HTTP request.** That converts an L3/L4
  check into an application-aware one: it needs request framing, protocol
  knowledge, and a decision about what a "healthy" response is — and it would
  still lie for any non-HTTP backend. The reference keeps handshake semantics
  and closes the rest of the gap with passive failover (retry on a failed
  upstream connect).

#### Resource handling

`freeaddrinfo(res)` and `close(sock)` run on both UP and DOWN outcomes — there
is a single exit after the `connect/poll` block. The only early return is a
`getaddrinfo` failure, which happens *before* `res` is valid, so nothing is
allocated there. A missing `freeaddrinfo` on the DOWN path leaks one
`addrinfo` per probe per interval: a slow, steady leak.

#### `check_loop` — sequential sweeps

- Backends are checked **one after another**, then the thread sleeps. The real
  period is `interval + total probe time`, not exactly `interval`.
- One slow backend delays every backend after it in the list, bounded by the
  2 s poll timeout each.
- `status.store()` and the log line happen **only when the status changes**;
  unconditional logging would spam one warning per DOWN backend every interval,
  forever.
- `while (running)` reads `std::atomic<bool>` — the only safe handshake with
  the destructor. A plain `bool` could be hoisted out of the loop at `-O2` and
  never observe `false`.
- `~HealthChecker` blocks for up to `interval_seconds`, because `sleep_for` is
  not interruptible. Known, accepted cost; the cleaner design is
  `condition_variable::wait_for`, which the destructor can wake immediately.
- Load-then-store in `check_loop` is not one atomic operation, and that is
  fine: the health checker is the **only writer** of `status`; proxy threads
  only read it.

---

## Part III — Epoll primer (Steps 8a–8b)

### 9. `EPOLLIN` / `EPOLLOUT`

"Read" and "write" are from **your process's** point of view, and they refer to
**one fd at a time** — not to "the connection".

| Flag | Literal meaning | What it concretely guarantees |
|---|---|---|
| `EPOLLIN` | `recv(fd, ...)` **will not block** | either bytes are available, **or** EOF is pending (returns 0), **or** an error is pending |
| `EPOLLOUT` | `send(fd, ...)` **will not block** | the socket's send buffer has at least some room, so `send` accepts ≥1 byte |

Two consequences that trip people up:

- `EPOLLIN` on the **listener** doesn't mean "bytes to read" — it means
  `accept()` will return a connection without blocking. Same flag, different
  meaning because the fd is a listener.
- `EPOLLIN` includes EOF. "Readable" is not "has data"; a half-closed socket is
  readable *forever* (it keeps returning 0), which is why you must stop
  subscribing once you've handled EOF.

A socket fd is bidirectional, so both conditions can be true simultaneously:
the peer can still be sending to you (`EPOLLIN`) while your send buffer is full
(`EPOLLOUT` false). They're independent — that's the whole reason for the next
two concepts.

### 10. `client_read_closed` / `backend_read_closed`

These mean **"the peer has finished sending to us"**, i.e. our *read* direction
on that fd is finished. They are **not** "we closed the fd".

- Set in `handle_client_read` when `recv(client_fd)` returns `0` (client did
  `close()` or `shutdown(SHUT_WR)`) — and also when `recv` returns a fatal
  error, since either way no more bytes will ever come from that side.
- Set in `handle_backend_read` symmetrically for the backend.

What it does *not* mean:

- We did not `close` anything. The fd is still open.
- We can still **write** to that peer. A TCP connection has two independent
  half-closes; the client closing its sending half leaves our sending half
  usable. That's exactly why master responds with
  `shutdown(backend_fd, SHUT_WR)` rather than `close(backend_fd)`: "client is
  done uploading, so tell the backend no more requests are coming — but keep
  reading its response."
- The session is not dead. It only dies when **both** read sides are closed
  **and** both buffers have drained (`check_session_done`).

So the flag names are "read closed" = "our reading from this side is over", not
"this side is closed".

### 11. `c2b_buffer` / `b2c_buffer`

The names are the direction of the **payload**, not the fd that owns them:

| Buffer | Name means | Written by (producer) | Read/drained by (consumer) |
|---|---|---|---|
| `c2b_buffer` | **c**lient **to** **b**ackend | `handle_client_read`: `recv(client_fd)` → `tail` | `handle_backend_write`: `send(backend_fd)` from `head` |
| `b2c_buffer` | **b**ackend **to** **c**lient | `handle_backend_read`: `recv(backend_fd)` → `tail` | `handle_client_write`: `send(client_fd)` from `head` |

Each buffer sits **between one reader and one writer**, and it exists because
those two are decoupled in an event loop: the read happens on one wakeup, the
write may only partially succeed, and the remainder must live somewhere until
the next wakeup.

The part that looks backwards in `update_session_epoll` — and is worth
memorising — is that a buffer's fullness controls the **opposite** fd's
`EPOLLIN`:

```
client fd:   EPOLLIN  gated by c2b_buffer->space()      (where client bytes go)
             EPOLLOUT gated by !b2c_buffer->empty()     (what we owe the client)
backend fd:  EPOLLIN  gated by b2c_buffer->space()      (where backend bytes go)
             EPOLLOUT gated by !c2b_buffer->empty()     (what we owe the backend)
             + !backend_connected (waiting for connect result)
```

Read it as: "stop pulling from a source when its destination queue is full;
start pushing to a destination when its queue is non-empty."

### 12. Summary

- **`EPOLLIN`** = `recv` on this fd won't block (data, EOF, or error pending).
  On the listener = `accept` won't block.
- **`EPOLLOUT`** = `send` on this fd won't block (send buffer has room). Nearly
  always true, hence subscribe only while you have queued bytes or a connect in
  flight.
- **`client_read_closed` / `backend_read_closed`** = that peer finished sending
  to us (EOF or fatal read error). Our write half to it still works; only
  `close_session` ends everything.
- **`c2b_buffer`** = bytes taken from the client, not yet delivered to the
  backend. **`b2c_buffer`** = bytes taken from the backend, not yet delivered
  to the client.
- **Backpressure rule**: a full `c2b` removes `EPOLLIN` from the client; a full
  `b2c` removes `EPOLLIN` from the backend. A non-empty buffer adds `EPOLLOUT`
  on its destination fd.

---

## Part IV — The epoll engine: five reads in brief (Step 8b)

Read-only study of V1's `src/epoll_core/epoll_core.{h,cpp}` (556 lines in
`../load-balancer-from-scratch`, line numbers from V1 `master`). We write the
engine in Phase 2 §10a.

### 13. The one difference from `epoll_echo`

`epoll_echo` drops leftover bytes when `send()` would block (`EAGAIN`). The
engine keeps them in a 16 KiB buffer and asks epoll to wake it later
(`EPOLLOUT`). Buffers, masks and `Session` all exist to remember that partial
work between wakeups.

### 14. `Buffer` (`epoll_core.h:13-36`)

- Fixed `char data[16384]` + `head`/`tail`; `length() = tail - head`,
  `space() = sizeof(data) - tail` (tail room only).
- `consume(n)`: `head += n` (no copy); if `head == tail` reset both to 0.
  Sent bytes just become an ignored hole at the front.
- `compact()`: `memmove` the unsent `[head, tail)` to offset 0; only called
  when `space() == 0` (`if (space() == 0) compact(); if (space() == 0) return;`).
  A full tail with `head > 0` is not really full.
- Lazy: `unique_ptr<Buffer>` on `Session`, `make_unique` on first bytes,
  `reset()` when emptied (frees 16 KiB).

### 15. `Session` and the containers (read 1)

- One session = client fd + backend fd + one buffer per direction + flags.
  Per direction: (`client_read_closed`, `c2b_buffer`) and
  (`backend_read_closed`, `b2c_buffer`). Per fd masks: `client_events`,
  `backend_events`. Session-level: `fully_closed`, `backend_connected`,
  `failover_retries`, `connect_start_time`, `client_ip`.
- `sessions` map holds **two keys per session** (client fd, backend fd) →
  same `shared_ptr`; an event only gives you an fd.
- `pending_connects` set = sessions whose backend connect is not done. The
  sweep needs to list them without scanning all sessions, and the backend fd
  changes on retry.
- `shared_ptr` because `close_session` erases map entries mid-handler; the
  caller's copy keeps the object alive.

### 16. `update_session_epoll` — who gets woken (`epoll_core.cpp:46-82`)

```
client fd:  EPOLLIN  if !client_read_closed && c2b_buffer.space() > 0
            EPOLLOUT if b2c_buffer non-empty
backend fd: EPOLLIN  if !backend_read_closed && b2c_buffer.space() > 0
            EPOLLOUT if !backend_connected || c2b_buffer non-empty
```

- Full destination buffer removes `EPOLLIN` from the source → TCP window fills
  = backpressure. `EPOLLOUT` only while bytes are queued (otherwise always
  writable → spin). Only calls `epoll_ctl(MOD)` when the mask changes; a MOD
  failure closes the session.

### 17. The loop (`start()`, `epoll_core.cpp:94-255`)

- Listener: `SO_REUSEADDR` + `SO_REUSEPORT`, non-blocking, `listen(SOMAXCONN)`,
  `epoll_create1(0)`, ADD listener `EPOLLIN`. `MAX_EVENTS = 1024`.
- `timeout_ms = pending_connects.empty() ? -1 : 50`. `-1` sleeps until ready;
  50 ms tick lets the sweep enforce `connect_timeout_ms = 250` on a blackholed
  SYN (kernel alone would retry ~127 s). `EINTR` (`SIGUSR1`) → retry.
- Per event: listener → `handle_new_connection`; unknown fd → `continue`;
  `backend_fd && !backend_connected` → connect-result path; `EPOLLERR` →
  `close_session`; else client/backend `EPOLLIN` → read handler, `EPOLLOUT` →
  write handler (`!fully_closed` guard).
- Unknown fd is normal: the events array is a snapshot; an earlier event in
  the same batch may have closed that session (erased both fds).
- After dispatch: sweep `pending_connects` older than 250 ms → mark DOWN,
  retry or close.

### 18. Accept, connect, failover (reads 4; `:256-414`)

- `accept` until `EAGAIN` (backlog can hold many); non-blocking; `inet_ntop`
  for client IP; insert client fd into `sessions` **before** epoll ADD; then
  `connect_session_backend`.
- `active_connections.fetch_add(1)` happens there, not at accept — no backend
  chosen yet; an in-flight connect counts as load (line ~322).
- Budget: `max_retries = passive_failover ? backends.size() : 1`;
  `failover_retries` lives on the session and accumulates across re-entries
  (SO_ERROR path, timeout sweep) → at most N attempts per session, so an
  all-down pool cannot retry forever.
- `connect()`:
  - `-1/EINPROGRESS` → register backend `EPOLLIN|EPOLLOUT`,
    `backend_connected = false`, insert into `pending_connects`;
  - immediate error (`ECONNREFUSED`) → fd never registered/counted: just
    `close()`, mark DOWN, `continue` if failover, else return false;
  - `0` → connected immediately, flush `c2b_buffer`.
- Completion: ignore the event mask, read `getsockopt(SO_ERROR)` (read-and-clear).
  `0` = connected: erase pending, flush bytes queued during the handshake,
  apply pending half-close, recompute mask. Non-zero = failed: mark DOWN,
  retry or close.
- Retry cleanup at top of `connect_session_backend`: close old backend fd
  (`remove_epoll` → erase → `close` → `-1`) and `fetch_sub(1)` on old
  `backend_node` then `nullptr`. Without it every retry leaks +1 on the old
  backend (pointer overwritten, cannot decrement later) → wrong least-conn
  counts forever.

### 19. Read, write, half-close, teardown (read 5; `:415-556`)

- Read handler: lazy buffer; `compact()` if tail full; return if still no
  space; `recv` into `data + tail`; forward with one `send`; `EAGAIN` keeps
  bytes in buffer.
- `recv == 0` or fatal error → `*_read_closed = true`; fd stays open. If the
  opposite buffer is empty → `shutdown(other_fd, SHUT_WR)`; otherwise FIN is
  deferred until the write handler drains and `reset()`s the buffer.
  `shutdown(SHUT_WR)` not `close`: half-close sends FIN and still lets the
  response be read; `close` kills both ways and with unread data may send RST,
  destroying the response.
- Write handler: one `send` per wakeup, not a loop. `n > 0` → `consume(n)`,
  reset if empty (maybe shutdown opposite), `update_session_epoll`,
  `check_session_done`. `EAGAIN` → do nothing (bytes stay, `EPOLLOUT` stays).
  `n == 0` or hard error → `close_session`.
- `check_session_done`: close only when both read sides closed **and** both
  buffers empty.
- `close_session` order (`:530-556`):
  1. `if (fully_closed) return;`
  2. `pending_connects.erase(session);`
  3. if `backend_node`: `fetch_sub(1)`; `backend_node = nullptr`;
  4. client fd: `remove_epoll` → `close` → `sessions.erase(fd)` → `fd = -1`;
  5. backend fd: same;
  6. `fully_closed = true`.
  - DEL before close (after close = `EBADF`/`ENOENT`, number may be reused);
    erase before `-1`; null node = decrement exactly once (never negative);
    latch prevents double close / double decrement when EOF/error/timeout
    converge.
  - Not reset: buffers (freed when last `shared_ptr` dies), read flags, cached
    masks, failover counters; unsent bytes are dropped.
- `~EpollCore` (`:19-23`) closes only `server_fd` and `epoll_fd`. Closing the
  epoll fd does **not** close registered fds; there is no graceful shutdown,
  process exit does it. `start()` loops forever, so the dtor is practically
  dead code.

---
