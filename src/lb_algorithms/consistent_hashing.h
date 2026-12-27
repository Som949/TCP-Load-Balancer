#pragma once
#include "../common/backend.h"
#include "lb_algorithms.h"
#include <cstddef>
#include <map>
#include <string>
#include <vector>

class ConsistentHashing : public LbAlgorithm {
public:
  // build a fixed ring at startup; dynamic pool changes are not implemented.
  ConsistentHashing(const std::vector<Backend> &initial_backends,
                    int virtual_nodes = 100);
  ~ConsistentHashing() override = default;

  Backend *select_backend(std::vector<Backend> &backends,
                          const std::string &client_ip) override;

private:
  int virtual_nodes;
  std::map<size_t, size_t> hash_ring; // hash -> index into backends;
  void add_node(size_t backend_index, const std::string &ip, int port);
};
