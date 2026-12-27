#pragma once
#include <arpa/inet.h>
#include <atomic>
#include <cstring>
#include <mutex>
#include <netdb.h>
#include <netinet/in.h>
#include <string>
#include <sys/socket.h>
#include <utility>

enum class BackendStatus { UP, DOWN };

struct Backend {

  // status and counters cross the health-check, selection and session cleanup
  // threads, so use atomics instead of lock around all access.

  std::string ip;
  int port;
  std::atomic<BackendStatus> status;
  std::atomic<int> active_connections;
  std::atomic<int> backend_selections;
  struct sockaddr_in addr;
  std::atomic<bool> addr_resolved;
  std::mutex address_mutex;

  Backend(std::string ip, int port)
      : ip(ip), port(port), status(BackendStatus::UP), active_connections(0),
        backend_selections(0), addr_resolved(false) {
    memset(&addr, 0, sizeof(addr));
    resolve_address();
  }

  bool resolve_address() {
    std::lock_guard<std::mutex> lock(address_mutex);
    // cache successfull ipv4 resolution. a failure stays retryable if dns
    // becomes available later.

    if (addr_resolved.load()) {
      return true;
    }

    struct addrinfo hints, *res = nullptr;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;

    if (getaddrinfo(ip.c_str(), std::to_string(port).c_str(), &hints, &res) ==
            0 &&
        res) {
      memcpy(&addr, res->ai_addr, sizeof(struct sockaddr_in));
      freeaddrinfo(res);
      addr_resolved.store(true);
      return true;
    }
    return false;
  }

  // atomics/mutexes can't be copied. backen live in a vector, so allow moving
  // values as that vector grows during c1li parsing.
  Backend(const Backend &) = delete;
  Backend &operator=(const Backend &) = delete;

  // transfer the current values; the destination gets its own default mutex,
  // which protexts future resolutions of that desitnation object.

  Backend(Backend &&other) noexcept
      : ip(std::move(other.ip)), port(other.port), status(other.status.load()),
        active_connections(other.active_connections.load()),
        backend_selections(other.backend_selections.load()), addr(other.addr),
        addr_resolved(other.addr_resolved.load()) {}
};
