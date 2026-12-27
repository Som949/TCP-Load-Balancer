# Self-check answers

Answers to the Step 10 questions, tied to this implementation.

1. **`recv() == 0` vs `-1` with `EAGAIN`.** `0` means orderly end-of-stream:
   the peer sent FIN (or called `shutdown(SHUT_WR)`); no more bytes will arrive
   in that direction. `-1` with `EAGAIN`/`EWOULDBLOCK` on a nonblocking socket
   means "nothing to read right now", not an error or EOF: leave the fd armed
   with `EPOLLIN` and return to the loop. `-1` with any other `errno` (and
   `EINTR` is retried) is a real failure. `EpollCore::handle_client_read` /
   `handle_backend_read` set `*_read_closed` only for `0` or a real error;
   `ProxyCore::relay_traffic` breaks on `0` and marks fatal on other errors.

2. **Why `shutdown()` rather than `close()` to wake the other thread.** In
   `ProxyCore`, two threads share one socket's fds through `ConnectionTracker`.
   `close()` only removes one descriptor reference: the socket stays open while
   the other reference exists, so a thread blocked in `recv()` on that socket
   can remain asleep. `shutdown()` acts on the underlying TCP connection and
   makes blocked `recv()`/`send()` calls return immediately (EOF/error), so both
   relay threads exit. `relay_traffic` uses `shutdown(SHUT_RDWR)` on a fatal
   error and `shutdown(SHUT_WR)` on clean EOF to preserve half-close. In
   `EpollCore` there is no blocked thread, but `SHUT_WR` still sends FIN in one
   direction while the other direction keeps draining.

3. **Why watch `EPOLLOUT` only when the buffer is not empty.** With
   level-triggered epoll, a writable socket is reported ready essentially all
   the time. If `EPOLLOUT` were always armed, every `epoll_wait` would return
   immediately even when there is nothing to send, burning CPU in a busy loop.
   `EpollCore::update_session_epoll` arms `EPOLLOUT` only when the associated
   buffer has bytes to flush (and on the backend while a nonblocking `connect`
   is still pending, to receive completion). When the buffer empties, the bit is
   removed.

4. **Why the backend is chosen once per connection, not once per request.**
   This is an L4 TCP proxy: it forwards an opaque byte stream and never parses
   HTTP or other request boundaries. One client TCP connection is mapped to one
   backend TCP connection at accept/connect time; all bytes on that flow keep
   going to that backend. Per-request routing would require protocol parsing
   and connection remapping/multiplexing, which this design deliberately avoids.
   (`select_backend` is called in `ProxyCore::start`'s handler and
   `EpollCore::connect_session_backend`.)

5. **Why atomics for `active_connections` but a mutex in least connections.**
   `active_connections` is updated when an upstream connects and in tracker
   teardown, and read by the algorithms; an atomic updates/reads it safely
   without a long-held lock. That alone does not make selection safe:
   `LeastConnections::select_backend` scans all backends and then picks a
   minimum. Without the mutex, concurrent callers could all read the same
   minimum before anyone's connection is counted and pile onto the same
   backend. The mutex serializes the scan-and-pick (a critical section), while
   atomic counters keep the separate setup/teardown updates safe.

6. **Why retrying an already-open TCP stream is unsafe.** TCP is a byte stream
   with no message boundaries and no built-in transaction identity. Once bytes
   have been sent or possibly received/processed by the old backend, opening a
   new backend and resending would duplicate or interleave those bytes, and the
   proxy does not know how much the application consumed or whether the first
   attempt had side effects. Retry is only done for the initial upstream
   connect failure before relaying (passive failover), where no request bytes
   have been delivered to a backend; failures after data is in flight close the
   session.

7. **What `SO_REUSEPORT` does for `-w N`.** In `main.cpp`, `-e -w N` starts N
   independent `EpollCore` instances, each creating its own listening socket on
   the same port. `SO_REUSEPORT` allows those N sockets to bind the same
   address/port; the kernel then load-balances new incoming connections across
   the listening sockets (and their epoll loops). It is not a thread pool
   sharing one listener; each worker has its own accept loop and epoll fd, and
   is pinned to CPU `i` here.

8. **What a TCP health check proves and what it does not.** `check_backend`
   opens a short-lived TCP connection (handshake) to each backend. Success
   proves the address resolves and a peer is listening and completing TCP
   handshakes at that moment. It does not prove the application protocol works
   (e.g. HTTP handler returns correct responses), does not test request/TLS
   behavior, does not cover the interval between probes (5 s default, 1 s in
   the failover test), and does not guarantee existing proxied sessions are
   healthy. A backend can fail right after a probe; passive failover covers
   connection-time failures that the proxy actually observes.

9. **Why virtual nodes in consistent hashing.** With one hash point per
   backend, a few backends divide the ring into uneven arcs, so one backend can
   own a much larger fraction of keys. Adding or removing that single point
   moves a large contiguous range. `ConsistentHashing` inserts 100 virtual
   nodes per backend (`ip:port#i`), giving each backend many small arcs so load
   spreads more evenly and a ring change only affects arcs near the affected
   virtual nodes. (This implementation uses `std::hash` and a fixed ring built
   at startup; it does not rebalance on runtime membership changes.)

10. **How a full buffer creates backpressure.** In `EpollCore`, when
    `c2b_buffer` has no space, `update_session_epoll` clears `EPOLLIN` on the
    client fd; when `b2c_buffer` is full it clears `EPOLLIN` on the backend fd.
    The proxy stops reading that socket, so its kernel receive buffer fills and
    TCP advertises a zero/smaller receive window to the sender, slowing or
    blocking it. Memory per session stays bounded (at most 16 KiB per direction,
    allocated only while queued). In `ProxyCore`, blocking `send()` similarly
    stalls the relay thread when the destination socket's send buffer fills,
    propagating backpressure through TCP while the source thread stops reading.
