#include <stdio.h>

typedef struct Node Node;

static u8 total; /* review: C019 */
static const u8 *bytes; /* expect: C003 */
static const u8* names;
static struct Other *other; /* expect: C003 */
static void (*callback)(u8 value);
static const char* const labels[] = {"a", "b"};

static u32 area(u32 width, u32 height) {
    return width * height;
}

static void read_node(void* context) {
    const Node* node = (const Node *)context; /* expect: C003 */
    callback((u8)*names);
    (void)node;
}
