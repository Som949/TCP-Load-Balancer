#include "consistent_hashing.h"
#include "common/backend.h"
#include <cstddef>
#include <functional>
#include <string>
#include <vector>

ConsistentHashing::ConsistentHashing(
    const std::vector<Backend> &initial_backends, int virtual_nodes)
    : virtual_nodes(virtual_nodes) {
  for (size_t i = 0; i < initial_backends.size(); i++) {
    add_node(i, initial_backends[i].ip, initial_backends[i].port);
  }
}

void ConsistentHashing::add_node(size_t backend_index, const std::string &ip,
                                 int port) {
  std::hash<std::string> hasher;
  for (int i = 0; i < virtual_nodes; i++) {
    std::string vnode_name =
        ip + ":" + std::to_string(port) + "#" + std::to_string(i);

    size_t hash_val = hasher(vnode_name);
    hash_ring[hash_val] = backend_index;
  }
}

Backend *ConsistentHashing::select_backend(std::vector<Backend> &backends,
                                           const std::string &client_ip) {
  if (backends.empty() || hash_ring.empty()) {
    return nullptr;
  }

  std::hash<std::string> hasher;

  size_t client_hash = hasher(client_ip);

  auto it = hash_ring.lower_bound(client_hash); // lower bound means clockwise walk.
  if (it == hash_ring.end()) {
    it = hash_ring.begin(); // wrap aound the ring
  }

  size_t backend_index = it->second;

  if (backends[backend_index].status == BackendStatus::DOWN) {
    auto search_it = it;
    while (true) {
      search_it++;
      if (search_it == hash_ring.end()) {
        search_it = hash_ring.begin();
      }
      if (search_it == it) {
        break;
      }
      if (backends[search_it->second].status == BackendStatus::UP) {
        backend_index = search_it->second;
        break;
      }
    }
  }

  Backend &selected = backends[backend_index];
  if (selected.status == BackendStatus::DOWN) {
    return nullptr;
  }
  selected.backend_selections.fetch_add(1);

  return &selected;
}
