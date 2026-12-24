#include "sets.h"

#include <stdio.h>

typedef enum : u8 {
    MENU_PAGE_CLOSED,
    PAUSE, /* expect: C015 */
    menu_page_open, /* expect: C010 */
    MENU_PAGE_COUNT, /* expect: C015 */
    MENU_PAGE_SETTINGS
} MenuPage;
static_assert(sizeof(MenuPage) == 1, "MenuPage is one byte");

typedef enum : u8 { /* expect: C014 */
    SAVE_KIND_FULL,
    SAVE_KIND_COUNT
} SaveKind;

typedef enum { /* expect: C014 */
    VIDEO_MODE_480I
} VideoMode;

enum Lane { /* expect: C014 */
    LANE_LEFT
};

/* Constants. */
enum {
    HURT_TICKS = 32
};

enum { /* expect: C017 */
    REST_TICKS = 16
};

#define PLAYER_COUNT 4 /* expect: C017 */
#define FALL_SPEED (0.35f) /* expect: C017 */
#define SAVE_BYTES (4 * 1024) /* expect: C017 */
#define HAS_SOUND 1
#define TITLE "Sample"
#if HAS_SOUND
#define SOUND_CHANNELS(count) ((count) * 2)
#endif

typedef struct {
    union { /* expect: C017 */
        float as_float;
        u32 as_bits;
    } depth;
} Vertex;

static void draw(MenuPage page) {
    switch (page) {
    case MENU_PAGE_CLOSED:
        break;
    default:
        report_unexpected_value("draw", "page", (u32)page);
        break;
    }
    switch (page) { /* expect: C016 */
    case MENU_PAGE_CLOSED:
        break;
    }
    switch (page) {
    case MENU_PAGE_CLOSED:
        switch (page) {
        default:
            report_unexpected_value("draw", "page", (u32)page);
        }
        break;
    default: /* expect: C016 */
        break;
    }
}

static u8 digit_of(char letter) {
    switch (letter) {
    case 'a':
        return 10;
    case 'b':
        return 11;
    default:
        return 0;
    }
}
