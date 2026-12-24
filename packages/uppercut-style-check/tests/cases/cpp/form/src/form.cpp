#include "form.hpp"

// The wrong kind of comment. /* expect: CPP030 */
class Shape
{ /* expect: CPP031 */
public:
    explicit Shape(u8 sides) : sides(sides) {
    }

    u8 sides;
};

namespace Shapes {
struct Square { /* expect: CPP032 */
    u8 wide;
    u8 high;
};
}

static void spacing(u8 count) {
    u8 lives{3}; /* expect: CPP032 */
    const Shape shape {Shape{4}}; /* expect: CPP032 */
    lives = lives+count; /* expect: CPP032 */
    spacing (lives); /* expect: CPP032 */
    if (lives > 3) return; /* expect: CPP033 */
    u8 row {0}, column {0}; /* expect: CPP033 */
    u8  padded {0}; /* expect: CPP034 */
    float half {.5f}; /* expect: CPP035 */
    row = count > 1 ? 1 : 2; /* expect: CPP035 */
    column = static_cast<u8>(padded + half + shape.sides);
}

struct Pair {
    u8 left {0};
    u8 right{0}; /* expect: CPP032 */
};
