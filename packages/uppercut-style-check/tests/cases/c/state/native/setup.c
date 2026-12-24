#include <stdlib.h>
#include <gsKit.h>

extern u8 _end[];

static u8* pool;

static void setup(void) {
    pool = malloc(1024);
}

static u32 depth_bits(float depth) {
    return *(u32*)&depth; /* expect: C026 */
}

static u32 depth_again(volatile u32* word, const u8* bytes) {
    u32 plain = *(volatile u32*)&plain;
    return plain + *(const u32*)bytes; /* review: C026 */
}

static u32 depth_union(float depth) {
    /* The float and its bits. */
    union {
        float as_float;
        u32 as_bits;
    } bits = {.as_float = depth};
    return bits.as_bits;
}

static u32 address_of(const void* pointer) {
    /* A pointer and an integer. */
    union { /* expect: C039 */
        const void* as_pointer;
        u32 as_word;
    } address = {.as_pointer = pointer};
    volatile u32* control = (volatile u32*)0x10003C00; /* expect: C035, C039 */
    return address.as_word + *control;
}
