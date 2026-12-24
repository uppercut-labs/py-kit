#include "uce/types.h"

#include <SDL3/SDL.h> /* expect: CPP025 */
#include <vector>

extern u8 current_level; /* expect: CPP019 */

static void game_step(Game* game) {
    Enemy* enemy {new Enemy()}; /* expect: CPP020 */
    delete enemy; /* expect: CPP020 */
    void* bytes {std::malloc(16)}; /* expect: CPP020 */
    new (bytes) Enemy();
    std::memset(game, 0, sizeof(*game)); /* expect: CPP027 */
    std::memset(game->bytes, 0, 16);
    u8 lives = 3; /* expect: CPP027 */
    u8 level {3};
    const std::vector<u8> levels = read_levels();
    game->lives = lives + level;
}
