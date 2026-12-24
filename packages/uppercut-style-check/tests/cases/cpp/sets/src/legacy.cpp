#include "legacy.hpp"

enum Page {
    PAGE_CLOSED,
    PAGE_OPEN
};

/* Constants. */
enum {
    LANE_COUNT = 3
};

static u8 page_count = 2; /* review: CPP019 */
