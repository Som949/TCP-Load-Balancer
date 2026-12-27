#pragma once
#include <chrono>
#include <ctime>
#include <iomanip>
#include <iostream>
#include <string>

namespace Logger {
// synchronous stderr logging keeps this small project dependency-free; it is
// intentionally not a high-throughput production logging subsystem.

inline std::string current_time() {
  auto now = std::chrono::system_clock::now();
  std::time_t now_time = std::chrono::system_clock::to_time_t(now);
  struct tm tm_buf{};
  localtime_r(&now_time, &tm_buf);
  char buffer[20];
  std::strftime(buffer, 20, "%Y-%m-%d %H:%M:%S", &tm_buf);
  return std::string(buffer);
}

#define LOG_INFO(msg)                                                          \
  std::cerr << "[" << Logger::current_time() << "] [INFO] " << msg << std::endl;

#define LOG_WARN(msg)                                                          \
  std::cerr << "[" << Logger::current_time() << "] [WARN] " << msg << std::endl;

#define LOG_ERROR(msg)                                                         \
  std::cerr << "[" << Logger::current_time() << "] [ERROR] " << msg            \
            << std::endl;

} // namespace Logger
