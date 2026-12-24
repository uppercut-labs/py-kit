#include "uce/types.h"

static u8 wrap(u8 value) { /* expect: C022 */
    /* Four lanes. */
    return value % 4;
}

static u8 limit(u8 value) {
    return value / 2;
}

static float clamp(float value, float low, float high) { /* expect: C022 */
    if (value < low) {
        return low;
    }
    return high;
}
