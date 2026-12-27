#include "round_robin.h"
#include "common/backend.h"
#include <cstddef>
#include <vector>

RoundRobin::RoundRobin() : counter(0) {}

Backend *RoundRobin::select_backend(std::vector<Backend> &backends,
                                    const std::string & /* client ip */) {
  if (backends.empty()) {
    return nullptr;
  }

  // consume at most one candidate per backend so an all-down pool terminates.

  for (size_t i = 0; i < backends.size(); ++i) {
    // fetch_add(1) atomically increms the countr and returns the val befoore
    // the increm.
    unsigned int index = counter.fetch_add(1) % backends.size();

    Backend &selected = backends[index];

    // the choice is per tcp connection, since the proxy forwards an opaque
    // stream and does not inspect individual HTTP requests.

    if (selected.status.load() == BackendStatus::UP) {
      selected.backend_selections.fetch_add(1);
      return &selected;
    }

    // if DOWN, the loop continues and it grabs the next one.
  }

  // if we checlked all backends and they are all down
  return nullptr;
}
