#include "near.hpp"

class CallVisitor : public Visitor<CallVisitor> {
public:
    bool VisitCall(const Call& call);
};

namespace { /* expect: CPP023 */
    void only_here() {
    }
}

static u8 storage[64]; /* review: CPP019 */

static Cache* cache() {
    return reinterpret_cast<Cache*>(storage);
}

static Cache cache_copy(u8 level) {
    if (level > 3) [[unlikely]] {
        return Cache {};
    }
    return *reinterpret_cast<Cache*>(storage);
}

static void scoped(const Player* ready) {
    if (ready == nullptr) {
        return;
    }
}

static void other_scope(bool ready) {
    if (!ready) {
        return;
    }
}

[[noreturn]] static void stop(void (*handler)()) {
    handler();
    const auto numbers = std::views::iota(0, 4);
}
