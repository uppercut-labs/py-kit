#include "state.h"
#include "audio.h"

#include <stdlib.h>
#include <gsKit.h> /* expect: C025 */

extern u8 current_stage; /* expect: C019 */
extern const u8 font_pixels[];
static u8 cached_stage; /* review: C019 */
u8 open_stage; /* review: C023 */

void sound_stop(void); /* expect: C023 */

void state_reset(void) {
    sound_stop();
    cached_stage = 0;
}

void state_forgotten(void) { /* expect: C023 */
}

static void state_empty() { /* expect: C023 */
}

static void allocate(void) {
    u8* bytes = malloc(16); /* expect: C020 */
    free(bytes); /* expect: C020 */
    if (bytes[0] == 1) {
        goto done; /* expect: C028 */
    }
    assert(bytes[0] == 2); /* expect: C029 */
done:
    state_empty();
}
