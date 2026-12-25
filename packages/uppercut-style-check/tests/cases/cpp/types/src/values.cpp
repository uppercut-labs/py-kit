#include "types.hpp"

static constexpr u8 PLAYER_LIMIT {4};

extern "C" int host_callback(int code);
int score_next(int score); /* expect: CPP001 */
u8 ready_count(const Player* player);
u8 is_player_ready(const Player* player); /* expect: CPP002 */

int main(int argc, char** argv) {
    return argc;
}

class Hook : public HostHook {
public:
    int run(int code) override;
    bool operator==(const Hook& other) const;
    Hook& operator++(int);
};

static void test_pointers(Player* player, u8 lives, bool is_open) {
    if (!player) { /* expect: CPP002 */
        return;
    }
    if (player && is_open) { /* expect: CPP002 */
        return;
    }
    if (!lives) { /* expect: CPP002 */
        return;
    }
    if (player == nullptr || lives == 0 || !is_open) {
        return;
    }
    Player* other {NULL}; /* expect: CPP003 */
}

static void take(const Player& player); /* expect: CPP003 */
static void take_scalar(const u8& lives); /* expect: CPP012 */
static void write(Player& player); /* expect: CPP012 */
static void write_pointer(Player* player);
static void move_in(Player&& player);
static void print(std::ostream& out, const Player* player);
static u16 total(const u16 (&values)[4]);
static u8 *bytes(); /* expect: CPP003 */

template <typename T>
static void assign(T& target, const T& value); /* review: CPP012 */

template <typename T>
static void show(const T& value); /* review: CPP003 */

class Track {
public:
    explicit Track(const Track& other);
    Track& operator=(const Track& other);
};

static void convert(float ratio, u32 size, Player* player) {
    const u8 percent {(u8)(ratio * 100.0f)}; /* expect: CPP007 */
    const u8 lane {u8(ratio)}; /* expect: CPP007 */
    const u8 slot {static_cast<u8>(ratio)};
    const u32 rest {(size) - 1};
    (void)player;
    Host* host {(Host*)player}; /* expect: CPP007 */
    std::vector<Player> players;
    std::sort(players.begin(), players.end(), [](const Player& left, const Player& right) {
        return left.score < right.score;
    });
    for (const Player& entry : players) {
        convert(entry.ratio, 0, nullptr);
    }
}

static u16 first; /* review: CPP019 */
static char level {3}; /* expect: CPP004 */
static size_t enemy_count {0}; /* expect: CPP005 */

static void loops() {
    for (u32 index {0}; index < PLAYER_LIMIT; ++index) { /* expect: CPP006 */
        write_pointer(nullptr);
    }
}

static void octal_loop() {
    for (u32 index {0}; index < 0400; ++index) { /* expect: CPP006 */
        write_pointer(nullptr);
    }
}

static void read_count(u16* count) { /* review: CPP011 */
    *count = 3;
}

using Score = u32; /* expect: CPP013 */
using Scores = std::vector<u32>;
using FrameCallback = void (*)(void* context, u32 tick);

struct Health { /* expect: CPP013 */
    u8 value;
};

struct Handle {
    u8 slot;
    u8 generation;
};
