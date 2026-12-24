#include "right.hpp"

static u8 volume_clamp(u8 volume) { /* expect: CPP022 */
    if (volume > 100) {
        return 100;
    }
    return volume;
}
