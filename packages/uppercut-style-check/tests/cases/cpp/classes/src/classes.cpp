#include "classes.hpp"

class Lease { /* review: CPP041 */
public:
    Lease(u8 slot); /* expect: CPP042 */
    explicit Lease(Pool* pool);
    Lease(u8 slot, u8 lane);

    ~Lease() {
        release(pool);
    }

private:
    Pool* pool;
};

class Single {
public:
    explicit Single(u8 slot, u8 lane = 0);
    Single(const Single&) = delete;
    Single& operator=(const Single&) = delete;

    ~Single() {
        release(pool);
    }

private:
    Pool* pool;
};

class Backwards {
private:
    u8 hidden;

public: /* review: CPP040 */
    u8 shown() const;
};

class Screen {
public:
    virtual ~Screen() = default;
    virtual void draw(const Frame* frame) const = 0;
    virtual void open(u8 page);
};

class MenuScreen : public Screen {
public:
    void draw(const Frame* frame) const; /* expect: CPP044 */
    void open(u8 page) override;
    void open(u32 page);
};

static void visit(const Pool* pool, const std::map<u8, u8>* lanes) {
    auto count = pool->count; /* expect: CPP042 */
    u16 total {0};
    const auto add = [&total](u8 value) {
        total = static_cast<u16>(total + value);
    };
    const auto add_all = [&](auto value) { /* expect: CPP044 */
        total = static_cast<u16>(total + value);
    };
    for (const auto& [key, value] : *lanes) {
        add(value);
    }
    for (const auto& entry : *lanes) { /* expect: CPP042 */
        add_all(entry.second + count);
    }
}

static auto make_adder() {
    return [](u8 value) {
        return value;
    };
}
