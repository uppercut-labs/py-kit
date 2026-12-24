#include "game.hpp"
#include "player.hpp" /* expect: CPP024 */

namespace { /* expect: CPP023 */
    u8 count;
}

namespace Player {
    struct Pending {
        u8 slot;
        u8 lane;
    };
}

void player_reset() {
}

void player_forgotten() { /* expect: CPP023 */
}

static void player_close(void) { /* expect: CPP023 */
    goto done; /* expect: CPP028 */
done:
    assert(count == 0); /* expect: CPP029 */
}

template <typename T>
void player_each(T value) {
}
