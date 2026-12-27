#include <arpa/inet.h>
#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <iostream>
#include <netinet/in.h>
#include <string>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <system_error>
#include <unistd.h>

namespace {
constexpr int MAX_EVENTS = 64;

bool set_non_blocking(int fd) {
  int flags = fcntl(fd, F_GETFL, 0);
  if (flags < 0) {
    return false;
  }

  return fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0;
}
} // namespace

int main(int argc, char *argv[]) {
  int port = argc > 1 ? std::stoi(argv[1]) : 9999;

  int listener = socket(AF_INET, SOCK_STREAM, 0);
  if (listener < 0) {
    std::cerr << "socket: " << strerror(errno) << '\n';
    return 1;
  }

  int opt = 1;
  setsockopt(listener, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

  sockaddr_in addr{};
  addr.sin_family = AF_INET;
  addr.sin_addr.s_addr = INADDR_ANY;
  addr.sin_port = htons(static_cast<uint16_t>(port));

  if (bind(listener, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0 ||
      listen(listener, SOMAXCONN) < 0) {
    std::cerr << "bind/listen: " << strerror(errno) << '\n';
    close(listener);
    return 1;
  }

  set_non_blocking(listener);

  int epoll_fd = epoll_create1(0);
  if (epoll_fd < 0) {
    std::cerr << "epoll_create1: " << strerror(errno) << '\n';
    close(listener);
    return 1;
  }

  epoll_event ev{};

  ev.events = EPOLLIN;
  ev.data.fd = listener;
  epoll_ctl(epoll_fd, EPOLL_CTL_ADD, listener, &ev);

  std::cout << "[epoll_echo] listening on " << port << '\n';

  epoll_event events[MAX_EVENTS];

  while (true) {
    int nfds = epoll_wait(epoll_fd, events, MAX_EVENTS, -1);
    if (nfds < 0) {
      if (errno == EINTR) {
        continue;
      }
      std::cerr << "epoll_wait: " << strerror(errno) << '\n';
      break;
    }

    for (int i = 0; i < nfds; i++) {
      int fd = events[i].data.fd;

      if (fd == listener) {
        // one readiness event can mean many queued connections
        while (true) {
          int client = accept(listener, nullptr, nullptr);
          if (client < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
              break;
            }
            if (errno == EINTR) {
              continue;
            }
            std::cerr << "accept: " << strerror(errno) << '\n';
            break;
          }

          set_non_blocking(client);
          epoll_event cev{};
          cev.events = EPOLLIN;
          cev.data.fd = client;
          epoll_ctl(epoll_fd, EPOLL_CTL_ADD, client, &cev);
        }
        continue;
      }

      char buffer[4096];
      ssize_t n = recv(fd, buffer, sizeof(buffer), 0);

      if (n > 0) {
        ssize_t sent = 0;
        while (sent < n) {
          ssize_t w = send(fd, buffer + sent, static_cast<size_t>(n - sent), 0);
          if (w < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
              break; // smoke tool: drop the remainder
            }
            if (errno == EINTR) {
              continue;
            }
            break;
          }
          sent += w;
        }
        continue;
      }

      if (n == 0) {
        // EOF: remove before close, or epoll_ctl reports EBADF/ENOENT
        epoll_ctl(epoll_fd, EPOLL_CTL_DEL, fd, nullptr);
        close(fd);
        continue;
      }

      if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) {
        continue; // spurious wakeup
      }

      epoll_ctl(epoll_fd, EPOLL_CTL_DEL, fd, nullptr);
      close(fd);
    }
  }

  close(epoll_fd);
  close(listener);
  return 0;
}
