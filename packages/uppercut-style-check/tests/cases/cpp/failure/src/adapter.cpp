/* style-allow-file: CPP045 the YAML library reports every failure by throwing */
#include "adapter.hpp"

#pragma pack(push, 1)
struct Record {
    u8 kind;
    u8 size;
};
#pragma pack(pop)

static bool yaml_read(const char* text) {
    try {
        parse(text);
    } catch (const YAML::Exception& error) {
        return false;
    }
    return true;
}
