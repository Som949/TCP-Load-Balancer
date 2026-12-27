#pragma once

#include "common/backend.h"
#include "lb_algorithms.h"
#include <mutex>
#include <string>
#include <vector>

class LeastConnections : public LbAlgorithm {
public:
  LeastConnections() = default;
  ~LeastConnections() override = default;

  Backend *select_backend(std::vector<Backend> &backends,
                          const std::string &client_ip) override;

private:
  // guards the scan so concurrent callers can't all ovservfe the same snapshot
  // and pick the saem currently-light backend
  std::mutex mtx;
};
