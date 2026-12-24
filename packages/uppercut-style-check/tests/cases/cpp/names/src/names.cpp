#include "names.hpp"

#define maxCount(value) (value) /* expect: CPP010 */

struct save_slot { /* expect: CPP010 */
    u8 slotIndex; /* expect: CPP010 */
    u8 level;
    bool shield; /* expect: CPP010 */
};

struct Size_t { /* expect: CPP010 */
    u8 wide;
    u8 high;
};

namespace saveWriter { /* expect: CPP010 */
    struct PendingWrite {
        u16 offset;
        u8 value;
    };
}

template <typename value> /* expect: CPP010 */
struct Box {
    value held;
    u8 count;

    void clear() {
        this->count = 0;
    }
};

class SaveSlot {
public:
    u8 index() const {
        return this->private_index; /* expect: CPP010 */
    }

    void OnOpen() override;
    void openNow(); /* expect: CPP010 */

    using value_type = std::vector<u8>;

private:
    u8 private_index;
    u8 level; /* expect: CPP010 */
};

class Track {
private:
    u8 m_index; /* expect: CPP010 */
    u8 volume_; /* expect: CPP010 */
    static constexpr u8 kLimit {3}; /* expect: CPP010 */
    static constexpr u8 LIMIT {3};
};

static auto level_next(u8 level) -> u8 { /* expect: CPP010 */
    return level;
}

template <typename Left, typename Right>
static auto add(Left left, Right right) -> decltype(left + right) {
    return left + right;
}

template <typename Visit> /* expect: CPP010 */
static void each(Visit visit) {
    visit(1);
}

template <typename VisitFunction>
static void each_slot(VisitFunction visit) {
    visit(1);
}

void SaveSlot::OnOpen() {
    const auto measure = [](u8 value) -> u8 {
        return value;
    };
    measure(1);
}
