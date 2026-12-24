#include "types.h"

#include <stdio.h>
#include <string.h>

/* Constants. */
enum {
    PAD_COUNT = 4,
    PALETTE_COUNT = 256,
    TILE_COUNT = 1000
};

static u16 first; /* review: C019 */
static int lives; /* expect: C001 */
static uintptr_t anchor; /* expect: C001 */
static u16 combo;
static u8 paused = 1; /* expect: C002 */
static bool is_ready;
static u8 is_loud; /* expect: C002 */
static u8 loaded;
static u8 stage_speed;

typedef struct {
    u8 shielded; /* review: C002 */
    u8 seed;
} Slot;

static u8 slot_can_open(const Slot* slot) { /* expect: C002 */
    return slot->seed;
}

static bool slot_is_open(const Slot* slot) {
    loaded = 200;
    return slot->shielded == 1 && loaded > 3;
}

int main(int argc, char** argv) {
    printf("%d", (int32_t)combo);
    return argc;
}

static char difficulty = 3; /* expect: C004 */
static char separator;
static void mark(char label); /* review: C004 */
static bool exists;
static char initial = 'a';
static unsigned char damage; /* expect: C001, C004 */

static void sizes(const u8* data, size_t count) {
    size_t enemy_count = 3; /* expect: C005 */
    size_t name_count = strlen("four");
    size_t length = count;
    combo = (u16)(name_count + length + data[0]);
}

static void loops(u8* palette) {
    for (u32 pad = 0; pad < PAD_COUNT; ++pad) { /* expect: C006 */
        palette[pad] = 0;
    }
    for (u8 index = 0; index < PALETTE_COUNT; ++index) { /* expect: C006 */
        palette[index] = 0;
    }
    for (i32 slot = 0; slot < 8; ++slot) { /* expect: C006 */
        palette[slot] = 0;
    }
    for (u8 index = 0;; ++index) {
        palette[index] = 1;
        if (index == UINT8_MAX) {
            break;
        }
    }
    for (u16 tile = 0; tile < TILE_COUNT; ++tile) {
        palette[tile & 255] = 2;
    }
    for (u16 step = 0; step < 250; step += 100) {
        palette[step] = 3;
    }
    for (u32 cursor = 0; cursor < 200; ++cursor) {
        cursor += palette[cursor];
    }
}
