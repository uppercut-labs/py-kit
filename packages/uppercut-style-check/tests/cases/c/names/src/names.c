#include <stdio.h>

#define max_count 3 /* expect: C010, C017 */
#define SQUARE(value) ((value) * (value))
#define inline __inline

typedef struct {
    bool is_ready;
    bool shield; /* expect: C010 */
    bool connected;
    bool held;
    u8 lifeCount; /* expect: C010 */
} player_t; /* expect: C010 */

typedef u32 RandomState; /* expect: C013 */
typedef player_t* PlayerList;
typedef void (*ReportFunction)(u32 value);
typedef struct Hidden Hidden;
typedef u32 AliasedWord __attribute__((may_alias));

static const float GRAVITY = 0.35f;

static void drawMenu(void) { /* expect: C010 */
}

static u32 state_next(u32 state) {
    return state + 1;
}

typedef struct {
    float x;
} Vec1;

static void aim(const player_t* player, bool* out) { /* review: C011 */
    *out = player->is_ready;
}

static void aim_at(const player_t* player, bool* is_on_target_ptr) {
    *is_on_target_ptr = player->is_ready;
}

static void fill(u8* bytes) {
    bytes[0] = 1;
}

static void scale(Vec1 vector) { /* review: C012 */
    fill((u8*)0);
}

static void scale_by_pointer(Vec1* vector) {
    memset(vector, 0, sizeof(*vector)); /* review: C027 */
    *vector = (Vec1){.x = 1.0f};
}
