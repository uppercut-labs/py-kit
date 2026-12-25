#include "state.h"

static const char* const FIRST_TITLE = "Start";
static const char* current_title; /* review: C019 */

static void title_reset(void) {
    current_title = FIRST_TITLE;
}
