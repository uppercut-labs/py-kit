#include <stdio.h>

// The wrong kind of comment. /* expect: C030 */
/* TODO fix the clamp later. */ /* expect: C030 */

/* score = score + 1; */ /* expect: C030 */

/* the score never wraps. */ /* expect: C030 */

/* The score never wraps */ /* expect: C030 */

/* The score is kept as one number, and a */
/* long comment may use two blocks. */
/* score.c, read by the menu */
static u8 best; /* review: C019 */
static u8 score; /* 0 to 99 */

static void brace(void)
{ /* expect: C031 */
    if (score > 1) {
        score = 0;
    }
    else { /* expect: C031 */
        score = 1;
    }
    if (score > 1)
    { /* expect: C031 */
        score = 0;
    } else if (score > 0) {
        score = 1;
    } else {
        score = 2;
    }
}

struct Shape
{ /* expect: C031 */
    float x;
};

static void space(const u8* cursor) {
    if(score > 1) { /* expect: C032 */
        score=0; /* expect: C032 */
    }
    score = (u8)(score+1); /* expect: C032 */
    score = (u8)*cursor;
	score = 2; /* expect: C032 */
      score = 3; /* expect: C032 */
    score = (u8)(score +
                 1);
}

static void bodies(void) {
    u8 row, column; /* expect: C033 */
    if (score > 1) score = 0; /* expect: C033 */
    while (score > 1) { score = 0; } /* expect: C033 */
    row = 1; column = 2; /* expect: C033 */
    while (score < 3) {
        ++score;
    }
    for (u8 left = 0, right = 9; left < right; ++left) {
        score = left;
    }
}

static const char* const LONG_TEXT = "a literal may run past the limit because nothing can break it without changing the text";
static u32 wide_total(u32 first_value_of_the_table, u32 second_value_of_the_table, u32 third_value_of_the_entire_table) { /* expect: C034 */
    return first_value_of_the_table + second_value_of_the_table + third_value_of_the_entire_table;
}

static float forms(bool is_high) {
    float half = .5f; /* expect: C035 */
    float one = 1.f; /* expect: C035 */
    float third = 0.33; /* expect: C035 */
    u8 mask = 0xFF; /* expect: C035 */
    u8 low = 0xffu;
    for (u8 index = 0; index < 4; index++) { /* expect: C035 */
        mask = index;
    }
    mask++;
    return is_high ? half : one + third + low; /* expect: C035 */
}
