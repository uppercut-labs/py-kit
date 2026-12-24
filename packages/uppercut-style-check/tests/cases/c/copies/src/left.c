#include <stdio.h>

static u8 wrap(u8 value) { /* expect: C022 */
    return value % 4;
}

static u8 limit(u8 value) {
    return value;
}
