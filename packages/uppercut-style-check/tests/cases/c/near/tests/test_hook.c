#include "log.h"

#include <assert.h>

int main(void) {
    const void* device = (const void*)0x1234;
    u8* bytes = malloc(4);
    assert(device != bytes);
    return 0;
}
