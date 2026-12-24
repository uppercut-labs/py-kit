#include "sets.hpp"

enum class MenuPage : u8 {
    CLOSED = 0,
    MENU_PAGE_OPEN = 1, /* expect: CPP015 */
    COUNT = 2, /* expect: CPP015 */
    SETTINGS = 3
};
static_assert(sizeof(MenuPage) == 1, "One byte per page.");

enum class Lane { /* expect: CPP014 */
    LEFT
};

enum class SaveKind : u8 { /* expect: CPP014 */
    FULL
};

enum Legacy { /* expect: CPP014 */
    LEGACY_LEFT
};

enum { /* expect: CPP017 */
    HURT_TICKS = 32
};

#define PLAYER_COUNT 4 /* expect: CPP017 */

static u8 lanes(MenuPage page) {
    switch (page) {
    case MenuPage::CLOSED:
        return 1;
    case MenuPage::COUNT:
    default:
        report_unexpected_value("lanes", "page", static_cast<u32>(page));
        return 0;
    }
}

static u8 lanes_silently(MenuPage page) {
    switch (page) {
        case MenuPage::CLOSED: /* expect: CPP032 */
            return 1;
        default: /* expect: CPP016, CPP032 */
            return 0;
    }
}
