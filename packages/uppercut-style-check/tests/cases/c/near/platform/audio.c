#include "log.h"

#include <ogc/audio.h>

#define LIBRARY_LIMIT 4
#include <library.h>

static u8 ring[1024];
static u8 card[1024];
extern u8 __bss_end[];
extern char** environ;

void AUDIO_Init(u8* stack) {
    ring[0] = (u8)*stack;
    card[0] = ring[0];
}

JNIEXPORT void JNICALL Java_dev_sample_Touch_open(void) {
    log_line("%u", (u32)environ[0][0]);
}

static void AudioStop(void) { /* expect: C010 */
}

static void wait(u8* flags) {
    if (flags[0] > 1) [[unlikely]] {
        flags[0] = 0;
    }
    for (u32 index = 0; index < 8; ++index) {
        read_into(&index);
    }
}
