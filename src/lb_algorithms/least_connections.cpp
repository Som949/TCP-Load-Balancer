#include "least_connections.h"
#include "common/backend.h"
#include <mutex>
#include <string>
#include <vector>

Backend *LeastConnections::select_backend(std::vector<Backend> &backends,
                                          const std::string & /* client ip */) {

  if (backends.empty()) {
    return nullptr;
  }

  // serialize selection so concurrent callers don't all scan and pick the same
  // currently light backend at once. counters stay atomic because
  // setup/teardown updates happen outside this mutex. still best-effort: the
  // counds canchange while this scan runs.

  std::lock_guard<std::mutex> lock(mtx);

  Backend *least_loaded = nullptr;
  int min_conns = -1;

  for (auto &backend : backends) {
    if (backend.status == BackendStatus::DOWN) {

      continue;
    }

    const int conns = backend.active_connections.load();
    if (min_conns == -1 || conns < min_conns) {
      min_conns = conns;
      least_loaded = &backend;
    }
  }

  if (least_loaded != nullptr) {
    least_loaded->backend_selections.fetch_add(1);
  }

  return least_loaded;
}
