#include "failure.hpp"

#pragma pack(1) /* expect: CPP048 */

static bool config_read(const char* text) {
    try { /* expect: CPP045 */
        parse(text);
    } catch (const std::exception& error) {
        return false;
    }
    if (text[0] == '\0') {
        throw std::runtime_error("empty"); /* expect: CPP045 */
    }
    return dynamic_cast<const Reader*>(reader) != nullptr; /* expect: CPP045 */
}
