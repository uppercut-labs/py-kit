#include "tool.hpp"

#include <SDL3/SDL.h>

static void open_window() {
    Window* window {new Window()}; /* review: CPP020 */
    delete window;
}

static u32 bits(float depth, const u8* bytes, void* context, u32 base) {
    const u32 raw {*reinterpret_cast<const u32*>(&depth)}; /* expect: CPP026 */
    const u16 word {*reinterpret_cast<const u16*>(bytes + 2)}; /* expect: CPP049 */
    const u32 kept {*reinterpret_cast<const u32*>(context)};
    const u32 mapped {*reinterpret_cast<const u32*>(base + 4)};
    volatile u32* control {reinterpret_cast<volatile u32*>(0x10003c00)}; /* expect: CPP039 */
    return raw + word + kept + mapped + *control;
}

static std::optional<u8> level_parse(const char* text);

static u8 level_read(const char* text, const Setting* setting) {
    const std::optional<u8> level {level_parse(text)};
    if (!level.has_value()) {
        return level_parse("1").value(); /* expect: CPP021 */
    }
    return level.value() + setting->value() + *level; /* expect: CPP021 */
}
